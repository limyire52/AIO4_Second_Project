"""M1 보충 회시 검색과 출처 표시의 회귀 테스트."""
from __future__ import annotations

from importlib import import_module

workflow = import_module("1_agent_backend.agent.workflow")
guidance = import_module("1_agent_backend.agent.reference_guidance")

SOURCE = {"law": "근로기준법", "article": "제56조", "summary": "시험용 근거",
          "url": "https://www.law.go.kr/example", "verified": "verified"}


def _tools(reference=None):
    issue = {"issue_id": 1, "label": "연장근로", "law_refs": [SOURCE], "highlights": []}
    result = {"search_law_articles": lambda **kwargs: {
        "status": "success", "data": {"issue_links": [issue]}, "sources": [SOURCE],
        "missing_inputs": [], "error": None}}
    if reference is not None:
        result["search_reference_guidance"] = reference
    return result


def test_question_without_explanation_skips_reference():
    calls = []
    result = workflow.run_workflow(
        {"question": "연장근로수당", "reference_date": "2026-12-09"},
        _tools(lambda *args, **kwargs: calls.append(args) or []))
    assert calls == []
    assert result["reference_guidance"] == []
    assert "제56조" not in result["answer"]
    assert result["matched_issues"][0]["law_refs"][0]["article"] == "제56조"


def test_explanation_question_discloses_verified_reference(monkeypatch):
    candidate = {"title": "2024-근로기준법-질의회시집-고용노동부.pdf", "page": 355,
                 "excerpt": "연장근로수당 질의와 회신", "source_type": "reference_pdf"}
    monkeypatch.setattr(workflow, "verified_guidance", lambda item: item == candidate)
    calls = []
    result = workflow.run_workflow(
        {"question": "연장근로수당은 어떻게 판단하나요", "reference_date": "2026-12-09"},
        _tools(lambda *args, **kwargs: calls.append(args) or [candidate]))
    assert len(calls) == 1
    assert result["reference_guidance"] == [candidate]
    # 결론은 짧게, 질의회시 출처는 별도 필드에서 제공한다.
    assert "질의회시를 참고했습니다" not in result["answer"]
    assert result["reference_guidance"][0]["page"] == 355


def test_unverified_reference_is_excluded(monkeypatch):
    monkeypatch.setattr(workflow, "verified_guidance", lambda item: False)
    result = workflow.run_workflow(
        {"question": "연장근로수당을 설명해 주세요", "reference_date": "2026-12-09"},
        _tools(lambda *args, **kwargs: [{"title": "fake.pdf", "page": 1, "excerpt": "없는 내용"}]))
    assert result["reference_guidance"] == []
    assert "질의회시를 참고했습니다" not in result["answer"]


def test_reference_source_rejects_path_traversal():
    assert not guidance.verified_guidance({"title": "../secret.pdf", "page": 1, "excerpt": "x"})


def test_m2_clarification_is_available_to_continue_session():
    issue = {"issue_id": 1, "label": "연장근로", "law_refs": [SOURCE],
             "clarifications": ["실제 연장근로 시간은 몇 시간인가요?"], "highlights": []}
    tools = {"search_law_articles": lambda **kwargs: {
        "status": "success", "data": {"issue_links": [issue]}, "sources": [SOURCE],
        "missing_inputs": [], "error": None}}
    result = workflow.run_workflow({"question": "연장근로수당", "reference_date": "2026-12-09"}, tools)
    assert result["status"] == "partial"
    assert "실제 연장근로 시간은 몇 시간인가요?" in result["missing_inputs"]


def test_generated_unverified_amount_is_rewritten():
    result = workflow.run_workflow(
        {"question": "연장근로수당", "reference_date": "2026-12-09"}, _tools(),
        lambda items: {1: "수당은 999,999원입니다."})
    assert "999,999원" not in result["answer"]
    assert "AI 설명의 출처·수치 확인" in result["missing_inputs"]


def test_empty_question_requests_input_before_tool_call():
    called = []
    result = workflow.run_workflow(
        {"question": "  ", "reference_date": "2026-12-09"},
        {"search_law_articles": lambda **kwargs: called.append(kwargs)})
    assert called == []
    assert result["status"] == "needs_input"
