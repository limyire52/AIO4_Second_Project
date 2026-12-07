"""국가법령정보 공동활용 XML 클라이언트와 M2 응답 규격."""
from __future__ import annotations

import os
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from time import monotonic
from typing import Any, Literal
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree as ET

from pydantic import BaseModel, Field

BASE_URL = "https://www.law.go.kr"
MODULE_DIR = Path(__file__).resolve().parent
RESPONSE_LIMIT = 8 * 1024 * 1024


class LawAPIError(Exception):
    """사용자에게 표시할 수 있는 인증·통신·응답 오류."""


class ToolResult(BaseModel):
    status: Literal["success", "empty", "missing_input", "error"]
    data: dict[str, Any] = Field(default_factory=dict)
    sources: list[dict[str, Any]] = Field(default_factory=list)
    missing_inputs: list[str] = Field(default_factory=list)
    error: str | None = None


def response(status, data=None, sources=None, *, missing=(), error=None):
    return ToolResult(
        status=status, data=data or {}, sources=sources or [],
        missing_inputs=list(missing), error=error,
    ).model_dump()


def today_in_korea() -> date:
    return datetime.now(timezone(timedelta(hours=9))).date()


def api_date(value: str) -> date | None:
    if not re.fullmatch(r"\d{8}|\d{4}[-.]\d{2}[-.]\d{2}", value):
        return None
    try:
        return date.fromisoformat(value.replace(".", "-"))
    except ValueError:
        return None


def field(node: ET.Element, *names: str) -> str:
    for name in names:
        child = node.find(name)
        if child is not None:
            value = "".join(child.itertext()).strip()
            if value:
                return value
    return ""


def rows(root: ET.Element, key: str) -> list[ET.Element]:
    """레코드 태그명이 API별로 달라도 문서에 정의된 필드로 찾는다."""
    return [node for node in root.iter() if node.find(key) is not None]


def _read_oc() -> str:
    if "LAW_API_OC" in os.environ:
        return os.environ["LAW_API_OC"].strip()
    for path in (MODULE_DIR / ".env", MODULE_DIR.parent / ".env"):
        try:
            lines = path.read_text(encoding="utf-8-sig").splitlines()
        except FileNotFoundError:
            continue
        except (OSError, UnicodeError):
            raise LawAPIError(".env를 UTF-8로 읽을 수 없습니다.") from None
        for line in lines:
            key, separator, value = line.partition("=")
            if separator and key.strip() == "LAW_API_OC":
                return value.strip().strip("\"'")
    return ""


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class LawAPI:
    def __init__(self) -> None:
        self._oc = _read_oc()
        if not self._oc:
            raise LawAPIError("LAW_API_OC가 설정되지 않았습니다. 2_data_search/.env를 확인하세요.")
        self._opener = build_opener(_NoRedirect())
        self._deadline = monotonic() + 20
        self.warnings: list[str] = []

    def get(self, target: str, *, detail: bool = False, timeout: float = 4, **params) -> ET.Element:
        endpoint = "lawService" if detail else "lawSearch"
        query = urlencode({"OC": self._oc, "target": target, "type": "XML", **params})
        request = Request(f"{BASE_URL}/DRF/{endpoint}.do?{query}")
        timeout = min(timeout, self._deadline - monotonic())
        if timeout <= 0:
            raise LawAPIError(f"법제처 API 조회 시간을 초과했습니다 ({target}).")
        try:
            with self._opener.open(request, timeout=timeout) as result:
                payload = result.read(RESPONSE_LIMIT + 1)
            if len(payload) > RESPONSE_LIMIT:
                raise LawAPIError(f"법제처 API 응답 크기를 초과했습니다 ({target}).")
            root = ET.fromstring(payload)
        except (URLError, OSError, ET.ParseError, ValueError):
            raise LawAPIError(f"법제처 API에 연결할 수 없거나 XML 응답이 유효하지 않습니다 ({target}).") from None
        plain = (root.text or "").strip()
        if root.tag == "Law" and not len(root) and (
            "존재하지" in plain or ("일치하는" in plain and "없습니다" in plain)
        ):
            return ET.Element("empty")
        result_code = field(root, "resultCode")
        result_message = field(root, "resultMsg")
        if (root.tag.lower() in {"html", "response", "error", "resultmsg"}
                or result_code not in {"", "0", "00"}
                or (result_message and result_message.casefold() != "success" and not result_code)):
            raise LawAPIError(f"법제처 API가 요청을 거부했습니다. OC, 활용 권한과 호출 IP 등록을 확인하세요 ({target}).")
        if not len(root) and plain:
            raise LawAPIError(f"법제처 API의 응답 형식이 유효하지 않습니다 ({target}).")
        return root

    def optional(self, target: str, **params) -> ET.Element:
        try:
            return self.get(target, timeout=3, **params)
        except LawAPIError as error:
            message = str(error)
            if message not in self.warnings:
                self.warnings.append(message)
            return ET.Element("empty")

    def result(self, found: list, data: dict, sources: list | None = None) -> dict:
        if self.warnings:
            data["warnings"] = self.warnings
        if found:
            return response("success", data, sources)
        if self.warnings:
            return response("error", data, error=self.warnings[0])
        return response("empty", data)
