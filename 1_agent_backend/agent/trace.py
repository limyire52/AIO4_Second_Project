"""M1 실행 추적 — 상태 코드와 소요 시간만 남긴다.

질문 원문, 문서 본문, 금액, 모델 내부 추론은 기록하지 않는다.
파일 기록은 `M1_TRACE=off`로 끄고, `M1_TRACE_DIR`로 위치를 바꾼다.
평가 실행기는 같은 이벤트를 메모리(`trace_sink`)로 받는다.
"""
from __future__ import annotations

import json
import os
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAX_EVENTS = 200
_FOLDER_CACHE: dict[str, Path | None] = {}


def new_run_id() -> str:
    return uuid.uuid4().hex[:16]


def _folder() -> Path | None:
    """추적 폴더를 준비한다. 꺼져 있거나 만들 수 없으면 None."""
    setting = (os.getenv("M1_TRACE", "on") or "on").lower()
    if setting in {"off", "0", "false"}:
        return None
    if setting in _FOLDER_CACHE:
        return _FOLDER_CACHE[setting]
    target = str(os.getenv("M1_TRACE_DIR") or (ROOT / "dev" / "traces"))
    try:
        Path(target).mkdir(parents=True, exist_ok=True)
        folder: Path | None = Path(target)
    except OSError:
        folder = None
    _FOLDER_CACHE[setting] = folder
    return folder


def _counts(response: dict) -> dict:
    return {
        "response_status": response.get("status"),
        "summary_items": len(response.get("summary_items") or []),
        "calculations": len(response.get("calculations") or []),
        "missing_inputs": len(response.get("missing_inputs") or []),
        "documents": len(response.get("documents") or []),
    }


def tool_counts(state: dict) -> dict[str, int]:
    """관찰 기록의 Tool별 상태 횟수. 이름과 상태 코드만 센다."""
    counts: dict[str, int] = {}
    for item in state.get("observations") or []:
        if not isinstance(item, dict):
            continue
        key = f"{item.get('tool')}:{item.get('status')}"
        counts[key] = counts.get(key, 0) + 1
    return counts


def record(state: dict, *, node: str, status: str, duration_ms: float,
           observation: dict | None = None, counts: dict | None = None) -> None:
    """노드 1회 실행 이벤트를 남긴다."""
    event = {
        "ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
        "run_id": state.get("run_id"),
        "node": node,
        "status": status,
        "duration_ms": round(duration_ms, 2),
        "steps": len(state.get("decisions") or []),
        "tools": counts if counts is not None else tool_counts(state),
    }
    if observation:
        event["last_tool"] = f"{observation.get('tool')}:{observation.get('status')}"
    response = state.get("response")
    if isinstance(response, dict):
        event.update(_counts(response))
    sink = state.get("trace_sink")
    if isinstance(sink, list) and len(sink) < MAX_EVENTS:
        sink.append(event)
    folder = _folder()
    if folder is None:
        return
    path = folder / f"{datetime.now(timezone.utc):%Y-%m-%d}.jsonl"
    try:
        with path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(event, ensure_ascii=False) + "\n")
    except OSError:
        pass
