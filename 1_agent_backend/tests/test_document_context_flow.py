"""외부 API 없이 M3 본문 → M1 Context → M2 검색어 경계를 검증한다."""
from importlib import import_module
from pathlib import Path
import json

context = import_module("1_agent_backend.agent.document_context")
workflow = import_module("1_agent_backend.agent.workflow")
graph = import_module("1_agent_backend.agent.graph")


def test_masked_contract_context_reaches_law_lookup_without_private_text(monkeypatch):
    file_id = "a" * 32
    fixture = Path(__file__).resolve().parents[2] / "3_analytics" / "tests" / "fixtures" / "contract.pdf"
    monkeypatch.setattr(graph, "resolve_file", lambda value: fixture if value == file_id else None)
    extracted = import_module("3_analytics.extract")._extract_with_backend(file_id, str(fixture))
    assert extracted["data"]["masked_pages"]
    assert "홍길동" not in str(extracted["data"]["masked_pages"])
    calls = []
    tools = {
        "extract_document_facts": lambda **kwargs: extracted,
        "search_standard_templates": lambda **kwargs: {"status": "empty", "data": {}, "sources": [],
                                                       "missing_inputs": [], "error": None},
        "search_law_articles": lambda **kwargs: calls.append(kwargs) or {
            "status": "empty", "data": {"issue_links": []}, "sources": [],
            "missing_inputs": [], "error": None},
        "map_document_facts": lambda facts: facts,
    }
    result = workflow.run_workflow({"question": "이 계약서 전체의 근로시간과 급여를 확인해 주세요",
                                    "reference_date": "2026-12-09", "file_ids": [file_id]}, tools)
    assert calls
    assert "근로시간" in calls[0]["issue"]
    assert "홍길동" not in calls[0]["issue"]
    assert result["documents"] and "masked_pages" not in result["documents"][0]


def test_document_fact_prevents_duplicate_question_but_ocr_candidate_does_not():
    question = "실제 근무시간은 몇 시간인가요?"
    ready = {"data": {"masked": True, "facts": [{"field": "work_hours", "needs_review": False}]}}
    uncertain = {"data": {"masked": True, "facts": [{"field": "work_hours", "needs_review": True}]}}
    assert context.clarification_answered(question, {"file": ready}, "")
    assert not context.clarification_answered(question, {"file": uncertain}, "")


def test_local_context_selects_relevant_page_and_never_invents_missing_text():
    documents = {"file": {"data": {"masked": True, "masked_pages": [
        "근로계약서\n휴게시간 12:00~13:00", "임금\n연장수당 250000원"]}}}
    selected = context.select_context("연장수당을 확인해 주세요", documents)
    assert selected[0]["page"] == 2
    assert context.select_context("연장수당", {"file": {"data": {"masked": True}}}) == []


def test_whole_document_terms_include_later_pages_without_leaking_names():
    documents = {"file": {"data": {"masked": True, "masked_pages": [
        "근로계약서 이름 [이름]", "휴게시간 12:00~13:00", "연장수당 250000원"]}}}
    terms = context.whole_document_terms(documents)
    assert "근로시간" not in terms
    assert "휴게시간" in terms and "연장근로" in terms
    assert "[이름]" not in " ".join(terms)


def test_stream_result_creates_followup_session(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    router = import_module("1_agent_backend.api.router")
    monkeypatch.setattr(router.graph, "run_agent", lambda *args, **kwargs: {
        "status": "needs_input", "missing_inputs": ["실제 근무시간을 알려 주세요."]})
    monkeypatch.setattr(router, "create_session", lambda request, missing: "session-demo")
    app = FastAPI()
    app.include_router(router.router)
    response = TestClient(app).post("/v1/analyze/stream", json={
        "question": "연장수당 확인", "reference_date": "2026-12-09"})
    events = [json.loads(line) for line in response.text.splitlines()]
    assert events[-1]["data"]["session_id"] == "session-demo"


def test_continue_reuses_original_document_and_adds_answer(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    router = import_module("1_agent_backend.api.router")
    file_id = "b" * 32
    initial = {"question": "근로시간 확인", "reference_date": "2026-12-09",
               "file_ids": [file_id], "file_access_tokens": {file_id: "token"}}
    monkeypatch.setattr(router, "load_session", lambda session_id: {"request": initial})
    monkeypatch.setattr(router, "authorized_file", lambda identifier, token: Path("demo.pdf")
                        if (identifier, token) == (file_id, "token") else None)
    calls = []
    monkeypatch.setattr(router.graph, "run_agent", lambda payload: calls.append(payload) or {
        "status": "completed", "answer": "추가 답변을 반영했습니다."})
    monkeypatch.setattr(router, "update_session", lambda *args: None)
    app = FastAPI()
    app.include_router(router.router)
    response = TestClient(app).post("/v1/analyze/session-demo/continue", json={"answer": "주 40시간"})
    assert response.status_code == 200
    assert calls[0]["file_ids"] == [file_id]
    assert "주 40시간" in calls[0]["additional_note"]
