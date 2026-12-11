"""M2 queries contain controlled issue/slot labels and the case reference date."""
from __future__ import annotations

from importlib import import_module

query = import_module("1_agent_backend.agent.law_query")
store = import_module("1_agent_backend.agent.case_store")
workflow = import_module("1_agent_backend.agent.workflow")


def test_issue_slot_query_excludes_personal_text_and_fact_values():
    case = store.new_case()
    case.active_issues = ["unfair_dismissal"]
    result = query.build_law_query(
        case=case, current_issues=[], focus={"skill": "dismissal"},
        masked_question="홍길동 직원 7명이고 010-1234-5678로 해고 통보를 받았습니다",
        document_context=[], documents={}, skill_context={},
    )
    assert "부당해고" in result
    assert "상시 근로자 수" in result
    assert "홍길동" not in result and "010" not in result and "7명" not in result


def test_workplace_mapping_adds_only_controlled_term():
    case = store.new_case()
    result = query.build_law_query(
        case=case, current_issues=[], focus={}, masked_question="잔업대가 뭔가요?",
        document_context=[], documents={},
        skill_context={"matches": [{"search_terms": ["연장근로", "010-1234-5678"]}]},
    )
    assert "연장근로" in result
    assert "010" not in result


def test_additional_note_maps_to_legal_topic_without_sending_fact_values():
    result = query.build_law_query(
        case=store.new_case(), current_issues=[], focus={},
        masked_question="수당을 받을 수 있나요?",
        masked_note="11월에는 밤 10시 이후에도 근무했습니다",
        document_context=[], documents={}, skill_context={},
    )
    assert "야간근로" in result
    assert "11월" not in result and "10시" not in result


def test_workplace_mapping_rejects_unapproved_korean_name():
    result = query.build_law_query(
        case=store.new_case(), current_issues=[], focus={}, masked_question="현장 용어 질문",
        document_context=[], documents={},
        skill_context={"matches": [{"search_terms": ["홍길동", "연장근로"]}]},
    )
    assert "연장근로" in result and "홍길동" not in result


def test_explicit_article_keeps_law_name_without_overlapping_shorter_law():
    refs = query._explicit_refs("근로기준법 시행령 제9조를 알고 싶어요")
    assert refs == ["근로기준법 시행령 제9조"]


def test_historical_case_date_is_used_on_followup(tmp_path, monkeypatch):
    monkeypatch.setenv("M1_CASE_DB", str(tmp_path / "cases.sqlite3"))
    case = store.new_case()
    case.reference_date = "2020-01-01"
    case.reference_date_source = "user"
    store.SQLiteCaseRepository().save(case)
    calls = []
    tools = {"search_law_articles": lambda **kwargs: calls.append(kwargs) or {
        "status": "empty", "data": {}, "sources": [], "missing_inputs": [], "error": None}}
    workflow.run_workflow({"question": "해고 통보를 받았습니다", "reference_date": None,
                           "case_id": case.case_id, "thread_id": case.thread_id}, tools)
    assert calls and all(call["reference_date"] == "2020-01-01" for call in calls)
    assert all("해고" in call["issue"] for call in calls)


def test_categories_are_allowlisted():
    assert query.allowed_categories(["급여·수당", "홍길동의 사적인 내용"]) == ["급여·수당"]
