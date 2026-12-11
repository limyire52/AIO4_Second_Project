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
from ..agent.consultation import masked_text

ROOT = Path(__file__).resolve().parents[2]
SESSION_TTL = timedelta(hours=24)


def _folder() -> Path:
    folder = Path(os.environ.get("M1_SESSION_DIR", ROOT / "dev" / "sessions")).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _safe_request(request: dict) -> dict:
    """Keep legacy continuation usable while masking free text before disk writes."""
    safe = dict(request)
    safe.pop('_case_memory', None)  # The case repository owns structured case memory.
    for key in ("question", "additional_note"):
        if isinstance(safe.get(key), str):
            safe[key] = masked_text(safe[key])
    for key in ("confirmed_inputs", "payroll", "_roster_state"):
        if isinstance(safe.get(key), dict):
            value = safe[key]
            if key == "_roster_state":
                safe[key] = {name: item for name, item in value.items()
                             if name in {"worker_candidates", "choices", "options", "pending", "scope_pending",
                                         "requested_scope", "scope_resolved_generic", "worker_ref",
                                         "file_hash", "scope_unresolved", "weekly_scope", "other_scope",
                                         "provisional_weekly_hours", "provisional_paid_defaults",
                                         "paid_dialogue_stage", "last_paid_question", "include_choice_pending",
                                         "rate_from_answer", "ocr_confirmed", "answer_errors", "assumed_fields",
                                         "assumptions", "key_unknown", "schedule_flow", "answered_questions"}}
                if isinstance(value.get("options"), dict):
                    safe[key]["options"] = {name: item for name, item in value["options"].items()
                                             if name in {"hourly_wage", "record_type", "inputs_confirmed",
                                                         "premium_applies", "holiday_dates", "holidays_confirmed",
                                                         "overnight_confirmed", "weekly_paid_hours",
                                                         "other_paid_hours", "paid_hours_confirmed",
                                                         "start_date", "end_date", "paid_period_confirmed"}}
            else:
                safe[key] = {name: masked_text(item) if isinstance(item, str) else item
                             for name, item in value.items()}
    return safe


def create_session(request: dict, missing_inputs: list[str]) -> str:
    session_id = token_urlsafe(24)
    now = _now()
    record = {
        "session_id": session_id,
        "request": _safe_request(request),
        "missing_inputs": missing_inputs,
        "asked_clarifications": [],
        "clarify_turn_count": 0,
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


def delete_case_sessions(case_id: str) -> int:
    """Delete legacy follow-up records tied to a removed consultation."""
    count = 0
    for path in _folder().glob("*.json"):
        if path.is_symlink():
            continue
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        if isinstance(record, dict) and (record.get("request") or {}).get("case_id") == case_id:
            path.unlink(missing_ok=True)
            count += 1
    return count


def update_session(session_id: str, request: dict, missing_inputs: list[str]) -> None:
    record = load_session(session_id)
    if record is None:
        return
    record["request"] = _safe_request(request)
    record["missing_inputs"] = missing_inputs
    (_folder() / f"{session_id}.json").write_text(
        json.dumps(record, ensure_ascii=False), encoding="utf-8"
    )


def save_clarifications(session_id: str, asked: list[str], turn_count: int) -> None:
    """M1: 실제로 노출한 확인 질문과 답변 턴 수만 세션에 보존한다."""
    record = load_session(session_id)
    if record is None:
        return
    record["asked_clarifications"] = list(dict.fromkeys(asked))
    record["clarify_turn_count"] = max(0, turn_count)
    (_folder() / f"{session_id}.json").write_text(
        json.dumps(record, ensure_ascii=False), encoding="utf-8"
    )


def save_focus(session_id: str, focus: dict, issues: list[dict]) -> None:
    """후속 질문용 주제와 항목 제목만 보존하고 분석 결과·원문을 중복 저장하지 않는다."""
    record = load_session(session_id)
    if record is None:
        return
    record["focus"] = {key: focus.get(key) for key in
                       ("skill", "topic", "person", "period", "full_review")}
    record["issue_titles"] = {str(issue["issue_id"]): issue.get("title", "")
                              for issue in issues if isinstance(issue, dict)
                              and isinstance(issue.get("issue_id"), int)}
    (_folder() / f"{session_id}.json").write_text(
        json.dumps(record, ensure_ascii=False), encoding="utf-8"
    )
