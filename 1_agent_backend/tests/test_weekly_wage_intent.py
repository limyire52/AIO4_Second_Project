"""근무표 총임금 요청은 검증된 M3 행·계산 없이 금액을 만들지 않는다."""
from importlib import import_module
from pathlib import Path

import pytest

intent = import_module("1_agent_backend.agent.weekly_wage_intent")
workflow = import_module("1_agent_backend.agent.workflow")
graph = import_module("1_agent_backend.agent.graph")


def _tool_result(data):
    return {"status": "success", "data": data, "sources": [],
            "missing_inputs": [], "error": None}


def _tools(calls, work_log=None):
    return {
        "extract_document_facts": lambda **kwargs: _tool_result({
            "masked": True, "kind": "unknown", "source_format": "pdf", "pages": 2,
            "facts": [{"field": "hourly_wage", "value": "12000", "unit": "원/시간",
                       "raw_text": "시급 12,000원", "page": 1,
                       "extraction_method": "text", "needs_review": False}],
            "work_log": work_log or {"applied": False, "records": []}}),
        "search_standard_templates": lambda **kwargs: _tool_result({}),
        "search_law_articles": lambda **kwargs: calls.append("law") or _tool_result({}),
        "calculate_labor": lambda **kwargs: calls.append("calc") or _tool_result({}),
    }


@pytest.mark.parametrize("question,weeks", [
    ("'정지우'의 1주차, 2주차 총임금 계산해줘", [1, 2]),
    ("정지우의 1, 2주차 총급여는?", [1, 2]),
])
def test_intent_extracts_person_and_weeks(question, weeks):
    parsed = intent.detect(question)
    assert parsed == {"kind": "weekly_total_wage", "target_name": "정지우", "weeks": weeks}


def test_followup_can_supply_person_without_changing_original_question():
    parsed = intent.detect("1주차 총임금 계산해줘", "추가 답변: 정지우")
    assert parsed["target_name"] == "정지우"
    assert intent.detect("연장근로수당을 확인해줘") is None


def test_missing_file_requests_document_without_law_or_calculation():
    calls = []
    response = workflow.run_workflow(
        {"question": "'정지우'의 1주차, 2주차 총임금 계산해줘",
         "reference_date": "2026-12-10"}, _tools(calls))
    assert response["status"] == "needs_input"
    assert "근무표 파일" in response["answer"]
    assert not calls and not response["calculations"]


def test_unstructured_schedule_reports_m3_gap_without_fabricating_wages(monkeypatch):
    monkeypatch.setattr(graph, "resolve_file", lambda _: Path("uploaded.pdf"))
    calls = []
    response = workflow.run_workflow(
        {"question": "'정지우'의 1주차, 2주차 총임금 계산해줘",
         "reference_date": "2026-12-10", "file_ids": ["file-id"]}, _tools(calls))
    assert response["status"] == "partial"
    assert "사람별·날짜별 근무 행" in response["answer"]
    assert "12,000원" not in response["answer"]
    assert response["documents"][0]["facts"][0]["value"] == "12000"
    assert not calls and response["calculations"] == []
    assert response["issue_links"] == []


def test_records_without_person_binding_do_not_use_other_workers_rows(monkeypatch):
    monkeypatch.setattr(graph, "resolve_file", lambda _: Path("uploaded.pdf"))
    calls = []
    log = {"applied": True, "records": [{"date": "2026-12-14", "check_in": "09:00"}]}
    response = workflow.run_workflow(
        {"question": "'정지우'의 1주차 총임금 계산해줘",
         "reference_date": "2026-12-10", "file_ids": ["file-id"]},
        _tools(calls, log))
    assert "근로자의 행을 식별" in response["answer"]
    assert not calls and not response["calculations"]
