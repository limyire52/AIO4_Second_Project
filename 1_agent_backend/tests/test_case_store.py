"""Case checkpoints retain safe fact candidates and obey expiry/deletion."""
from __future__ import annotations

import importlib
import sqlite3
from datetime import datetime, timedelta, timezone
from fastapi.testclient import TestClient

case_store = importlib.import_module("1_agent_backend.agent.case_store")
state = importlib.import_module("1_agent_backend.agent.state")
workflow = importlib.import_module("1_agent_backend.agent.workflow")


def test_reference_date_may_be_unknown_without_changing_existing_fields():
    request = importlib.import_module("1_agent_backend.schemas.contracts").AnalyzeRequest(question="도움이 필요합니다")
    assert request.reference_date is None
    assert request.file_ids == []


def test_two_turns_keep_fact_without_raw_question(tmp_path, monkeypatch):
    db = tmp_path / "cases.sqlite3"
    monkeypatch.setenv("M1_CASE_DB", str(db))
    first = workflow.run_workflow(
        {"question": "직원 7명입니다", "reference_date": "2026-12-08"},
        {"search_law_articles": lambda **kwargs: {"status": "empty", "data": {}, "sources": [], "missing_inputs": [], "error": None}},
    )
    assert "regular_employee_count" in case_store.SQLiteCaseRepository(db).load(first["thread_id"]).facts
    second = workflow.run_workflow(
        {"question": "해고 통보를 받았어요", "reference_date": "2026-12-08",
         "thread_id": first["thread_id"], "case_id": first["case_id"]},
        {"search_law_articles": lambda **kwargs: {"status": "empty", "data": {}, "sources": [], "missing_inputs": [], "error": None}},
    )
    saved = case_store.SQLiteCaseRepository(db).load(first["thread_id"])
    assert second["case_id"] == first["case_id"]
    assert saved.turn == 2
    assert saved.facts["regular_employee_count"].value == 7
    assert saved.facts["regular_employee_count"].status == "confirmed"
    assert "직원 7명입니다" not in db.read_bytes().decode("utf-8", errors="ignore")


def test_expiry_removes_checkpoint_and_delete_is_idempotent(tmp_path):
    db = tmp_path / "cases.sqlite3"
    repo = case_store.SQLiteCaseRepository(db)
    case = case_store.new_case()
    repo.save(case)
    assert repo.delete(case.case_id)
    assert not repo.delete(case.case_id)
    assert repo.load(case.thread_id) is None

    another = case_store.new_case()
    repo.save(another)
    with sqlite3.connect(db) as conn:
        conn.execute("UPDATE m1_cases SET expires_at = ? WHERE case_id = ?",
                     ((datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(), another.case_id))
    assert repo.load(another.thread_id) is None
    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT count(*) FROM checkpoints WHERE thread_id = ?",
                            (another.thread_id,)).fetchone()[0] == 0


def test_delete_case_api(tmp_path, monkeypatch):
    monkeypatch.setenv("M1_CASE_DB", str(tmp_path / "cases.sqlite3"))
    monkeypatch.setenv("M1_SESSION_DIR", str(tmp_path / "sessions"))
    repo = case_store.SQLiteCaseRepository()
    case = case_store.new_case()
    repo.save(case)
    session_store = importlib.import_module("1_agent_backend.api.session_store")
    session_id = session_store.create_session({"case_id": case.case_id, "question": "test"}, [])
    client = TestClient(importlib.import_module("dev.app").app)
    response = client.delete(f"/v1/cases/{case.case_id}")
    assert response.status_code == 200
    assert repo.load(case.thread_id) is None
    assert session_store.load_session(session_id) is None
    assert client.delete(f"/v1/cases/{case.case_id}").status_code == 404


def test_analyze_api_keeps_case_identity_across_turns(tmp_path, monkeypatch):
    monkeypatch.setenv("M1_CASE_DB", str(tmp_path / "cases.sqlite3"))
    monkeypatch.setenv("M1_SESSION_DIR", str(tmp_path / "sessions"))
    monkeypatch.setattr(workflow, "get_registered_tools", lambda: {
        "search_law_articles": lambda **kwargs: {
            "status": "empty", "data": {}, "sources": [], "missing_inputs": [], "error": None,
        },
    })
    client = TestClient(importlib.import_module("dev.app").app)
    first = client.post("/v1/analyze", json={"question": "직원 7명입니다", "reference_date": "2026-12-08"})
    assert first.status_code == 200
    identity = {key: first.json()[key] for key in ("case_id", "thread_id")}
    second = client.post("/v1/analyze", json={"question": "해고 통보를 받았어요",
                                              "reference_date": "2026-12-08", **identity})
    assert second.status_code == 200
    assert {key: second.json()[key] for key in identity} == identity
    assert case_store.SQLiteCaseRepository().load(identity["thread_id"]).facts["regular_employee_count"].value == 7
