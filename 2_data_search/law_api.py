"""국가법령정보 공동활용 XML 클라이언트와 M2 응답 규격."""
from __future__ import annotations

import os
import re
import threading
from collections import OrderedDict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from time import monotonic, sleep
from typing import Any, Literal
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener
from xml.etree import ElementTree as ET

from pydantic import BaseModel, Field

BASE_URL = "https://www.law.go.kr"
MODULE_DIR = Path(__file__).resolve().parent
RESPONSE_LIMIT = 8 * 1024 * 1024
# 시행일 판본 본문은 같은 키면 내용이 바뀌지 않으므로 길게, 목록·검색은 개정 반영을 위해 짧게 보관한다.
CACHE_DETAIL_TTL = 24 * 60 * 60
CACHE_SEARCH_TTL = 10 * 60
CACHE_MAX_BYTES = 32 * 1024 * 1024
CACHE_MAX_ENTRIES = 96
RETRY_DELAY = 0.3
REQUEST_TIMEOUT = 4.0
TOTAL_DEADLINE = 20.0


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


class ResponseCache:
    """법제처 응답 바이트를 TTL·용량 한도 안에서 보관한다."""

    def __init__(self, *, max_bytes: int = CACHE_MAX_BYTES, max_entries: int = CACHE_MAX_ENTRIES) -> None:
        self._items: OrderedDict[tuple, tuple[float, bytes]] = OrderedDict()
        self._lock = threading.Lock()
        self._max_bytes = max_bytes
        self._max_entries = max_entries
        self._bytes = 0
        self.hits = 0
        self.misses = 0

    def get(self, key: tuple) -> bytes | None:
        with self._lock:
            item = self._items.get(key)
            if item is None:
                self.misses += 1
                return None
            expires_at, payload = item
            if expires_at <= monotonic():
                self._drop(key)
                self.misses += 1
                return None
            self._items.move_to_end(key)
            self.hits += 1
            return payload

    def put(self, key: tuple, payload: bytes, ttl: float) -> None:
        if ttl <= 0 or len(payload) > self._max_bytes:
            return
        with self._lock:
            self._drop(key)
            self._items[key] = (monotonic() + ttl, payload)
            self._bytes += len(payload)
            while self._items and (len(self._items) > self._max_entries
                                   or self._bytes > self._max_bytes):
                self._drop(next(iter(self._items)))

    def clear(self) -> None:
        with self._lock:
            self._items.clear()
            self._bytes = 0
            self.hits = 0
            self.misses = 0

    def stats(self) -> dict[str, int]:
        with self._lock:
            return {"entries": len(self._items), "bytes": self._bytes,
                    "hits": self.hits, "misses": self.misses}

    def _drop(self, key: tuple) -> None:
        item = self._items.pop(key, None)
        if item:
            self._bytes -= len(item[1])


_CACHE = ResponseCache()


def clear_cache() -> None:
    """테스트·진단에서 캐시를 비운다."""
    _CACHE.clear()


def cache_stats() -> dict[str, int]:
    return _CACHE.stats()


def _cache_key(endpoint: str, target: str, params: dict[str, Any]) -> tuple:
    # OC는 키에 넣지 않는다. 키에 비밀값이 남지 않고 키 교체도 캐시에 영향을 주지 않는다.
    return (endpoint, target, tuple(sorted((str(key), str(value)) for key, value in params.items())))


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class LawAPI:
    def __init__(self) -> None:
        self._oc = _read_oc()
        if not self._oc:
            raise LawAPIError("LAW_API_OC가 설정되지 않았습니다. 2_data_search/.env를 확인하세요.")
        self._opener = build_opener(_NoRedirect())
        self._deadline = monotonic() + TOTAL_DEADLINE
        self.warnings: list[str] = []

    def get(self, target: str, *, detail: bool = False, timeout: float = REQUEST_TIMEOUT,
            **params) -> ET.Element:
        endpoint = "lawService" if detail else "lawSearch"
        key = _cache_key(endpoint, target, params)
        payload = _CACHE.get(key)
        if payload is None:
            query = urlencode({"OC": self._oc, "target": target, "type": "XML", **params})
            payload = self._download(f"{BASE_URL}/DRF/{endpoint}.do?{query}", target, timeout)
            _CACHE.put(key, payload, CACHE_DETAIL_TTL if detail else CACHE_SEARCH_TTL)
        try:
            root = ET.fromstring(payload)
        except ET.ParseError:
            raise LawAPIError(f"법제처 API의 XML 응답이 유효하지 않습니다 ({target}).") from None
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

    def _download(self, url: str, target: str, timeout: float) -> bytes:
        # 일시적인 연결 실패는 한 번만 재시도하고, 인증·형식 오류는 즉시 알린다.
        attempt = 0
        while True:
            attempt += 1
            remaining = self._deadline - monotonic()
            if remaining <= 0:
                raise LawAPIError(f"법제처 API 조회 시간을 초과했습니다 ({target}).")
            try:
                with self._opener.open(Request(url), timeout=min(timeout, remaining)) as result:
                    payload = result.read(RESPONSE_LIMIT + 1)
            except (URLError, OSError):
                if attempt >= 2 or self._deadline - monotonic() <= RETRY_DELAY + 1:
                    raise LawAPIError(f"법제처 API에 연결할 수 없습니다 ({target}).") from None
                sleep(RETRY_DELAY)
                continue
            if len(payload) > RESPONSE_LIMIT:
                raise LawAPIError(f"법제처 API 응답 크기를 초과했습니다 ({target}).")
            return payload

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
            # M1이 화면 상태를 partial로 표시할 수 있도록 부분 실패를 함께 알린다.
            data["warnings"] = list(self.warnings)
            data["degraded"] = {"partial": True, "reasons": data["warnings"]}
        if found:
            return response("success", data, sources)
        if self.warnings:
            return response("error", data, error=self.warnings[0])
        return response("empty", data)
