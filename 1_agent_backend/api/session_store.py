"""M1 분석 이어가기 세션 저장소.

추가 답변이 필요한 분석 요청만 짧은 기간 보관하고, 다음 요청에서
기존 입력과 사용자의 답변을 다시 분석할 수 있게 한다.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from secrets import token_urlsafe

ROOT = Path(__file__).resolve().parents[2]
SESSION_TTL = timedelta(hours=24)


def _folder() -> Path:
    folder = Path(os.environ.get("M1_SESSION_DIR", ROOT / "dev" / "sessions")).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _now() -> datetime:
    return datetime.now(timezone.utc)


def create_session(request: dict, missing_inputs: list[str]) -> str:
    session_id = token_urlsafe(24)
    now = _now()
    record = {
        "session_id": session_id,
        "request": request,
        "missing_inputs": missing_inputs,
        "created_at": now.isoformat(),
        "expires_at": (now + SESSION_TTL).isoformat(),
    }
    (_folder() / f"{session_id}.json").write_text(
        json.dumps(record, ensure_ascii=False), encoding="utf-8"
    )
    return session_id


def load_session(session_id: str) -> dict | None:
    if not isinstance(session_id, str) or not session_id or "/" in session_id or "\\" in session_id:
        return None
    path = _folder() / f"{session_id}.json"
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        expires_at = datetime.fromisoformat(record["expires_at"])
        if expires_at <= _now():
            path.unlink(missing_ok=True)
            return None
        return record
    except (OSError, ValueError, KeyError, json.JSONDecodeError):
        return None


def update_session(session_id: str, request: dict, missing_inputs: list[str]) -> None:
    record = load_session(session_id)
    if record is None:
        return
    record["request"] = request
    record["missing_inputs"] = missing_inputs
    (_folder() / f"{session_id}.json").write_text(
        json.dumps(record, ensure_ascii=False), encoding="utf-8"
    )
