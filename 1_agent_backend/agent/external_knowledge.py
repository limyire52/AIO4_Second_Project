"""M1이 현장 용어 자료와 로컬 Korean Law MCP를 선택적으로 조회한다."""
from __future__ import annotations

import importlib
import json
import os
from pathlib import Path
from queue import Empty, Queue
import re
import shutil
import subprocess
import sys
from threading import Thread
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
MCP_LAUNCHER = ROOT / "2_data_search" / "labor-slang-mapper" / "start_mcp.py"
MCP_SERVER = ROOT / "2_data_search" / ".mcp-runtime" / "node_modules" / "korean-law-mcp" / "build" / "index.js"
_ARTICLE = re.compile(r"제\s*\d+\s*조(?:의\s*\d+)?(?:\s*제\s*\d+\s*항)?$")
_LAW = re.compile(r"[가-힣·\s]{2,40}(?:법|령|규칙)$")
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}$")


def _result(status: str, data: dict[str, Any] | None = None, error: str | None = None) -> dict:
    return {"status": status, "data": data or {}, "sources": [],
            "missing_inputs": [], "error": error}


def retrieve_workplace_skill(question: str, reference_date: str) -> dict:
    """스킬이 참조하는 M2 사전을 로컬에서 검색한다. 개인 문서는 전달하지 않는다."""
    if not isinstance(question, str) or not question.strip():
        return _result("empty")
    try:
        retrieval = importlib.import_module("2_data_search.workplace_retrieval")
        context = retrieval.retrieve_workplace_context(
            question, reference_date if _DATE.fullmatch(reference_date or "") else None, limit=3)
        return _result("success" if context.get("matches") else "empty", context)
    except (ImportError, OSError, ValueError, TypeError) as exc:
        return _result("error", error=type(exc).__name__)


def mcp_available() -> bool:
    """서버 패키지가 실제로 준비된 경우에만 프로세스를 띄운다."""
    return (os.getenv("M1_KOREAN_LAW_MCP", "auto").lower() != "off"
            and MCP_LAUNCHER.is_file() and MCP_SERVER.is_file() and shutil.which("node") is not None)


class _StdioMcp:
    def __init__(self) -> None:
        flags = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
        self.process = subprocess.Popen(
            [sys.executable, "-B", str(MCP_LAUNCHER)], cwd=ROOT,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", bufsize=1, creationflags=flags)
        self.messages: Queue[dict | None] = Queue()
        Thread(target=self._read, daemon=True).start()
        self.sequence = 0

    def _read(self) -> None:
        try:
            for line in self.process.stdout:
                try:
                    value = json.loads(line)
                    if isinstance(value, dict):
                        self.messages.put(value)
                except json.JSONDecodeError:
                    continue
        finally:
            self.messages.put(None)

    def _send(self, value: dict) -> None:
        self.process.stdin.write(json.dumps(value, ensure_ascii=False) + "\n")
        self.process.stdin.flush()

    def request(self, method: str, params: dict, timeout: float = 12) -> dict:
        self.sequence += 1
        request_id = self.sequence
        self._send({"jsonrpc": "2.0", "id": request_id, "method": method, "params": params})
        while True:
            try:
                message = self.messages.get(timeout=timeout)
            except Empty as exc:
                raise TimeoutError("MCP response timed out") from exc
            if message is None:
                raise ConnectionError("MCP server closed")
            if message.get("id") == request_id:
                if "error" in message:
                    raise ValueError("MCP request failed")
                return message.get("result") or {}

    def close(self) -> None:
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait(timeout=2)
        for stream in (self.process.stdin, self.process.stdout):
            stream.close()


def lookup_law_with_mcp(law: str, article: str, reference_date: str) -> dict:
    """검증된 M2 근거의 조문만 MCP로 보충 조회한다. MCP 단독 결과는 인용하지 않는다."""
    if not (_LAW.fullmatch(law or "") and _ARTICLE.fullmatch(article or "")
            and _DATE.fullmatch(reference_date or "")):
        return _result("missing_input", error="법령명·조문·기준일 형식 확인")
    if not mcp_available():
        return _result("empty", {"reason": "mcp_runtime_unavailable"})
    session = None
    try:
        session = _StdioMcp()
        session.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                       "clientInfo": {"name": "labor-agent-m1", "version": "1.0"}})
        session._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        listing = session.request("tools/list", {})
        tool = next((item for item in listing.get("tools", []) if item.get("name") == "get_law_text"), None)
        if tool is None:
            return _result("empty", {"reason": "tool_unavailable"})
        schema = tool.get("inputSchema") or {}
        properties = schema.get("properties") or {}
        arguments = {key: value for key, value in (("lawName", law), ("lawId", law),
                     ("jo", article), ("efYd", reference_date.replace("-", "")))
                     if key in properties and (key != "lawId" or "lawName" not in properties)}
        if not set(schema.get("required") or []).issubset(arguments) or "jo" not in arguments:
            return _result("empty", {"reason": "unsupported_tool_schema"})
        result = session.request("tools/call", {"name": "get_law_text", "arguments": arguments})
        if result.get("isError"):
            return _result("error", error="MCP 조문 조회 실패")
        text = "\n".join(item.get("text", "") for item in result.get("content", [])
                         if isinstance(item, dict) and item.get("type") == "text")
        if not text.strip() or re.sub(r"\s+", "", article) not in re.sub(r"\s+", "", text):
            return _result("empty", {"reason": "article_not_confirmed"})
        # 원문을 응답에 중복 저장하지 않는다. M2의 검증된 인용만 최종 출력한다.
        return _result("success", {"law": law, "article": article,
                                   "reference_date": reference_date, "provider": "korean-law-mcp"})
    except (OSError, ValueError, ConnectionError, TimeoutError, BrokenPipeError) as exc:
        return _result("error", error=type(exc).__name__)
    finally:
        if session is not None:
            session.close()
