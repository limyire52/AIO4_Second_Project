"""외부 API 없이 M3 본문 → M1 Context → M2 검색어 경계를 검증한다."""
from importlib import import_module
from pathlib import Path
import json

context = import_module("1_agent_backend.agent.document_context")
workflow = import_module("1_agent_backend.agent.workflow")
graph = import_module("1_agent_backend.agent.graph")


def test_direct_contract_hours_question_uses_extracted_time_in_answer():
    response = {"documents": [{"kind": "contract", "facts": [
        {"field": "work_hours", "value": "09:00~18:00", "needs_review": True},
        {"field": "break_time", "value": "13:00~14:00", "needs_review": True}]}],
        "matched_issues": [{"title": "근로조건 명시", "assessment": {
            "status": "needs_review", "reason": "계약서의 근로시간 기재는 찾았습니다."}}],
        "assumed_conditions": []}
    state = {"response": response, "question_focus": {"skill": "work_hours"},
             "question_purpose": "계약서에서 근로시간 알려줘"}
    answer = workflow._answer(state)["response"]["answer"]
    assert "09:00~18:00" in answer and "13:00~14:00" in answer
    assert "원본과 대조" in answer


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


def test_new_question_reuses_completed_session_file_and_topic(monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    router = import_module("1_agent_backend.api.router")
    file_id = "c" * 32
    original = {"question": "김하늘 연장수당 확인해줘", "reference_date": "2026-12-10",
                "file_ids": [file_id], "file_access_tokens": {file_id: "token"}}
    monkeypatch.setattr(router, "load_session", lambda sid: {"request": original,
                        "focus": {"skill": "overtime", "topic": "연장근로수당", "person": "김하늘"},
                        "issue_titles": {"2": "연장근로수당"}})
    monkeypatch.setattr(router, "authorized_file", lambda fid, token: Path("demo.pdf")
                        if (fid, token) == (file_id, "token") else None)
    calls = []
    monkeypatch.setattr(router.graph, "run_agent", lambda payload: calls.append(payload.copy()) or {
        "status": "partial", "answer": "대상자의 기록을 확인해야 합니다.",
        "question_focus": {"skill": "overtime", "person": "박서연"}})
    monkeypatch.setattr(router, "update_session", lambda *args: None)
    monkeypatch.setattr(router, "save_focus", lambda *args: None)
    app = FastAPI()
    app.include_router(router.router)
    response = TestClient(app).post("/v1/analyze/session-demo/continue", json={
        "answer": "박서연은?", "mode": "question", "selected_issue_id": 2})
    assert response.status_code == 200
    assert calls[0]["question"] == "박서연은?"
    assert calls[0]["_prior_focus"]["skill"] == "overtime"
    assert calls[0]["file_ids"] == [file_id]


def test_clarification_skip_phrases_are_recognized_without_claiming_a_fact():
    for answer in ("모르겠어요", "모름", "기억 안 나요", "그냥 알려줘", "기본 기준으로", "넘어가"):
        assert context.clarification_answered("근로시간은 몇 시간인가요?", {}, answer)
        assert context.clarification_skipped(answer)


def test_general_analysis_two_followups_do_not_repeat_clarification(monkeypatch, tmp_path):
    from types import SimpleNamespace
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    router = import_module("1_agent_backend.api.router")
    monkeypatch.setenv("M1_SESSION_DIR", str(tmp_path / "sessions"))
    question = "실제 근로시간은 몇 시간인가요?"
    issue = {"issue_id": 1, "label": "근로시간", "law_refs": [], "clarifications": [question]}

    def agent(payload, **_kwargs):
        response = {"issue_links": [], "summary_items": [], "documents": [],
                    "missing_inputs": [], "matched_concepts": [], "precedents": [],
                    "assumed_conditions": []}
        state = {"response": response, "law": SimpleNamespace(data={"issue_links": [issue]}, sources=[]),
                 "question_focus": {}, "tools": {"map_law_issue": lambda value: [],
                 "map_document_facts": lambda facts: facts}, "documents": {}, "payload": payload,
                 "source_text": payload.get("question", "")}
        assembled = workflow._assemble(state)["response"]
        return {**assembled, "status": "partial" if assembled["assumed_conditions"] else "needs_input",
                "answer": "확인되지 않은 근로시간은 가정 조건입니다." if assembled["assumed_conditions"] else
                          "실제 근로시간 확인이 필요합니다.",
                "followup_questions": assembled["missing_inputs"]}

    monkeypatch.setattr(router.graph, "run_agent", agent)
    app = FastAPI()
    app.include_router(router.router)
    client = TestClient(app)
    first = client.post("/v1/analyze", json={"question": "근로시간을 확인해줘",
                        "reference_date": "2026-12-10"}).json()
    assert first["followup_questions"] == [question]
    session_id = first["session_id"]
    second = client.post(f"/v1/analyze/{session_id}/continue", json={"answer": "모르겠어요"}).json()
    assert second["followup_questions"] == []
    assert second["assumed_conditions"] == [question]
    third = client.post(f"/v1/analyze/{session_id}/continue", json={"answer": "그냥 알려줘"}).json()
    assert third["followup_questions"] == []
    saved = router.load_session(session_id)
    assert saved["asked_clarifications"] == [question]
    assert saved["clarify_turn_count"] == 2


def test_unverified_condition_explanation_reaches_final_answer():
    response = {
        "assumed_conditions": ["실제 근로시간은 몇 시간인가요?"],
        "matched_issues": [{
            "title": "근로시간",
            "description": "주 40시간이라면 해당 기준을 적용합니다. 40시간을 넘으면 초과 시간은 별도로 판단합니다.",
            "assessment": {"status": "needs_review", "reason": "실제 근로시간 확인이 필요합니다."},
            "calculations": [],
        }],
    }
    answer = workflow._answer({"response": response, "question_focus": {}})["response"]["answer"]
    assert "주 40시간이라면" in answer
    assert "40시간을 넘으면" in answer
    assert "1차 판단" in answer
