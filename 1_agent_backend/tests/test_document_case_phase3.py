"""M3 document facts become case evidence without overwriting user statements."""
from __future__ import annotations

from importlib import import_module
from pathlib import Path

consult = import_module("1_agent_backend.agent.consultation")
store = import_module("1_agent_backend.agent.case_store")
state = import_module("1_agent_backend.agent.state")
contracts = import_module("1_agent_backend.schemas.contracts")
workflow = import_module("1_agent_backend.agent.workflow")


def _document(facts, *, status="success", kind="contract"):
    return contracts.ToolResponse(status=status, data={"kind": kind, "masked": True,
                                                        "facts": facts, "masked_pages": [], "pages": 1})


def test_contract_fact_has_source_location_and_prevents_repeat_question():
    case = store.new_case()
    case.active_issues = ["annual_leave", "contract_terms"]
    documents = {"doc1": _document([{"field": "work_hours", "value": "09:00~18:00",
                                    "page": 2, "needs_review": False}])}
    merged = consult.merge_document_facts(case, documents, ["doc1"])
    assert merged.facts["work_schedule"].source == "document"
    assert merged.facts["work_schedule"].evidence_ref == "doc1:page:2"
    assert merged.facts["work_schedule"].status == "confirmed"
    assert merged.document_slot_status["work_schedule"] == "found"
    assert merged.facts["contract_document"].source == "document"
    understood = consult.understand_case(consult.masked_text("연차를 못 받았어요"), merged,
                                         {"skill": "annual_leave"})
    assert "work_schedule" not in [slot for slot, _ in consult.clarification_slots(merged, understood)]


def test_review_needed_document_value_is_not_confirmed_or_reasked():
    case = store.new_case()
    case.active_issues = ["wage_arrears"]
    merged = consult.merge_document_facts(case, {"doc1": _document([
        {"field": "monthly_salary", "value": "2500000", "page": 1, "needs_review": True},
    ])}, ["doc1"])
    assert merged.facts["agreed_wage"].status == "uncertain"
    understood = consult.understand_case(consult.masked_text("임금을 못 받았어요"), merged,
                                         {"skill": "wage"})
    assert "agreed_wage" not in [slot for slot, _ in consult.clarification_slots(merged, understood)]


def test_absent_and_failed_extraction_are_distinct():
    case = store.new_case()
    absent = consult.merge_document_facts(case, {"doc1": _document([])}, ["doc1"])
    failed = consult.merge_document_facts(case, {}, ["doc1"])
    assert absent.document_slot_status["work_schedule"] == "absent"
    assert failed.document_slot_status["work_schedule"] == "failed"


def test_user_document_conflict_keeps_user_value_and_marks_slot():
    case = store.new_case()
    case.facts["work_schedule"] = state.Fact(value="10:00~19:00", source="user", turn=1,
                                              status="confirmed")
    merged = consult.merge_document_facts(case, {"doc1": _document([
        {"field": "work_hours", "value": "09:00~18:00", "page": 1, "needs_review": False},
    ])}, ["doc1"])
    assert merged.facts["work_schedule"].value == "10:00~19:00"
    assert merged.conflicts == ["work_schedule"]
    assert merged.pending_question.slot == "work_schedule"


def test_free_text_document_value_is_not_persisted_as_fact():
    case = store.new_case()
    merged = consult.merge_document_facts(case, {"doc1": _document([
        {"field": "dismissal_reason", "value": "홍길동이 말했다", "page": 1,
         "needs_review": False},
    ])}, ["doc1"])
    assert "dismissal_reason" not in merged.facts
    assert merged.document_slot_status["dismissal_reason"] == "failed"


def test_graph_contract_upload_keeps_extracted_slot_for_next_turn(tmp_path, monkeypatch):
    monkeypatch.setenv("M1_CASE_DB", str(tmp_path / "cases.sqlite3"))
    monkeypatch.setattr(workflow, "authorized_file", lambda file_id, token: Path("doc1") if token == "token" else None)
    graph = import_module("1_agent_backend.agent.graph")
    document = _document([{"field": "work_hours", "value": "09:00~18:00", "page": 1,
                           "needs_review": False}])
    def extracted(payload, tools, confirmed, response, cache_enabled=False):
        return {"doc1": document} if payload.get("file_ids") else {}
    monkeypatch.setattr(graph, "_extract_documents", extracted)
    tools = {"search_law_articles": lambda **kwargs: {
        "status": "empty", "data": {}, "sources": [], "missing_inputs": [], "error": None}}
    first = workflow.run_workflow({"question": "연차를 못 받았어요", "reference_date": "2026-12-08",
                                   "file_ids": ["doc1"]}, tools)
    case = store.SQLiteCaseRepository().load(first["thread_id"])
    assert case.facts["work_schedule"].evidence_ref == "doc1:page:1"
    assert not any("근무 일정" in question for question in first["followup_questions"])
    second = workflow.run_workflow({"question": "계속 상담하고 싶어요", "reference_date": "2026-12-08",
                                    "case_id": first["case_id"], "thread_id": first["thread_id"],
                                    "file_access_tokens": {"doc1": "token"}}, tools)
    assert not any("근무 일정" in question for question in second["followup_questions"])


def test_expired_document_fact_is_removed_on_next_turn(tmp_path, monkeypatch):
    monkeypatch.setenv("M1_CASE_DB", str(tmp_path / "cases.sqlite3"))
    case = store.new_case()
    case.document_ids = ["doc1"]
    case.document_slot_status["work_schedule"] = "found"
    case.facts["work_schedule"] = state.Fact(value="09:00~18:00", source="document",
                                              evidence_ref="doc1:pdf_page:1", turn=1, status="confirmed")
    store.SQLiteCaseRepository().save(case)
    monkeypatch.setattr(workflow, "authorized_file", lambda file_id, token: None)
    tools = {"search_law_articles": lambda **kwargs: {
        "status": "empty", "data": {}, "sources": [], "missing_inputs": [], "error": None}}
    result = workflow.run_workflow({"question": "다시 확인해 주세요", "reference_date": "2026-12-08",
                                    "case_id": case.case_id, "thread_id": case.thread_id}, tools)
    loaded = store.SQLiteCaseRepository().load(case.thread_id)
    assert "work_schedule" not in loaded.facts
    assert loaded.document_slot_status["work_schedule"] == "failed"
    assert any("문서 접근 권한" in item for item in result["missing_inputs"])
