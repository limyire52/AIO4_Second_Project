"""Persist only the validated consultation envelope with a LangGraph checkpointer.

"""
from __future__ import annotations

import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Protocol, TypedDict
from uuid import uuid4

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import START, StateGraph

from .state import CaseState

ROOT = Path(__file__).resolve().parents[2]
IDENTIFIER = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


class CaseRepository(Protocol):
    def load(self, thread_id: str) -> CaseState | None: ...
    def save(self, case: CaseState) -> None: ...
    def delete(self, case_id: str) -> bool: ...


class _Envelope(TypedDict):
    case: dict[str, Any]


def _graph(saver: SqliteSaver):
    builder = StateGraph(_Envelope)
    builder.add_node("save_case", lambda state: {"case": state["case"]})
    builder.add_edge(START, "save_case")
    builder.set_finish_point("save_case")
    return builder.compile(checkpointer=saver)


class SQLiteCaseRepository:
    def __init__(self, path: Path | None = None, ttl: timedelta | None = None):
        self.path = path or Path(os.getenv("M1_CASE_DB", ROOT / "dev" / "cases.sqlite3"))
        hours = os.getenv("M1_CASE_TTL_HOURS", "24")
        try:
            configured = float(hours)
            if configured <= 0:
                raise ValueError
        except ValueError:
            configured = 24
        self.ttl = ttl or timedelta(hours=configured)

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
        conn.execute("CREATE TABLE IF NOT EXISTS m1_cases (case_id TEXT PRIMARY KEY, thread_id TEXT UNIQUE NOT NULL, expires_at TEXT NOT NULL)")
        conn.commit()
        return conn

    @staticmethod
    def _valid(value: str) -> bool:
        return isinstance(value, str) and bool(IDENTIFIER.fullmatch(value))

    def _expire(self, conn: sqlite3.Connection, saver: SqliteSaver) -> None:
        now = datetime.now(timezone.utc).isoformat()
        expired = conn.execute("SELECT thread_id FROM m1_cases WHERE expires_at <= ?", (now,)).fetchall()
        for (thread_id,) in expired:
            saver.delete_thread(thread_id)
        conn.execute("DELETE FROM m1_cases WHERE expires_at <= ?", (now,))
        conn.commit()

    def load(self, thread_id: str) -> CaseState | None:
        if not self._valid(thread_id):
            return None
        with self._connect() as conn:
            saver = SqliteSaver(conn)
            self._expire(conn, saver)
            row = conn.execute("SELECT case_id FROM m1_cases WHERE thread_id = ?", (thread_id,)).fetchone()
            if row is None:
                return None
            snapshot = _graph(saver).get_state({"configurable": {"thread_id": thread_id}})
            value = snapshot.values.get("case") if snapshot.values else None
            if not value:
                return None
            case = CaseState.model_validate(value)
            return case if case.case_id == row[0] and case.thread_id == thread_id else None

    def save(self, case: CaseState) -> None:
        if not self._valid(case.case_id) or not self._valid(case.thread_id):
            raise ValueError("Invalid case identifier")
        with self._connect() as conn:
            saver = SqliteSaver(conn)
            self._expire(conn, saver)
            existing = conn.execute("SELECT case_id FROM m1_cases WHERE thread_id = ?", (case.thread_id,)).fetchone()
            if existing is not None and existing[0] != case.case_id:
                raise ValueError("Thread belongs to a different case")
            existing_thread = conn.execute("SELECT thread_id FROM m1_cases WHERE case_id = ?", (case.case_id,)).fetchone()
            if existing_thread is not None and existing_thread[0] != case.thread_id:
                raise ValueError("Case belongs to a different thread")
            _graph(saver).invoke({"case": case.model_dump(mode="json")},
                                 {"configurable": {"thread_id": case.thread_id}})
            expires = (datetime.now(timezone.utc) + self.ttl).isoformat()
            conn.execute("INSERT INTO m1_cases(case_id, thread_id, expires_at) VALUES (?, ?, ?) "
                         "ON CONFLICT(case_id) DO UPDATE SET expires_at=excluded.expires_at",
                         (case.case_id, case.thread_id, expires))
            conn.commit()

    def delete(self, case_id: str) -> bool:
        if not self._valid(case_id):
            return False
        with self._connect() as conn:
            saver = SqliteSaver(conn)
            self._expire(conn, saver)
            row = conn.execute("SELECT thread_id FROM m1_cases WHERE case_id = ?", (case_id,)).fetchone()
            if row is None:
                return False
            saver.delete_thread(row[0])
            conn.execute("DELETE FROM m1_cases WHERE case_id = ?", (case_id,))
            conn.commit()
            return True


def new_case(thread_id: str | None = None) -> CaseState:
    return CaseState(case_id=uuid4().hex, thread_id=thread_id or uuid4().hex)


def record_local_case(payload: dict[str, Any], result: dict[str, Any]) -> None:
    """Give deterministic roster responses the same case lifecycle without storing text."""
    repo = SQLiteCaseRepository()
    case = repo.load(payload["thread_id"]) if payload.get("thread_id") else None
    if case is None:
        case = new_case()
    case.turn += 1
    case.reference_date = payload.get("reference_date") or case.reference_date
    case.reference_date_source = "user" if payload.get("reference_date") else case.reference_date_source
    case.document_ids = list(dict.fromkeys([*case.document_ids, *(payload.get("file_ids") or [])]))
    memory = payload.get('_case_memory') or {}
    if memory:
        for key in ('person_filter', 'document_type', 'work_conditions', 'issues',
                    'calc_result', 'assumptions', 'answered_questions'):
            if key in memory:
                setattr(case, key, memory[key])
    if result.get("payroll") and not memory.get("calc_result"):
        payroll = result["payroll"]
        case.calc_result = {
            "hourly_wage": payroll.get("hourly_wage"),
            "components": payroll.get("components") or {},
            "records": [{"date": row.get("date")} for row in payroll.get("records") or []
                        if isinstance(row, dict) and row.get("date")],
        }
    repo.save(case)
    result["case_id"] = case.case_id
    result["thread_id"] = case.thread_id
