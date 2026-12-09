"""M1 그래프의 인용 검증 회귀 테스트."""
from __future__ import annotations

from importlib import import_module

# 검증 상태 설계 참고 (코드 복사 없음):
# https://github.com/WenzhuoXu/lawgent/blob/main/legal_helper/citations/validate.py (MIT)
workflow = import_module("1_agent_backend.agent.workflow")
guard = import_module("1_agent_backend.agent.citation_guard")

SOURCE = {"law": "근로기준법", "article": "제56조", "summary": "시험용 근거",
          "url": "https://www.law.go.kr/example", "verified": "verified"}


def _tools():
    issue = {"issue_id": 1, "label": "연장근로", "law_refs": [SOURCE], "highlights": []}
    return {"search_law_articles": lambda **kwargs: {
        "status": "success", "data": {"issue_links": [issue]}, "sources": [SOURCE],
        "missing_inputs": [], "error": None}}


def test_unverified_article_in_generated_description_is_rejected():
    result = workflow.run_workflow(
        {"question": "연장근로", "reference_date": "2026-12-08"}, _tools(),
        lambda items: {1: "근로기준법 제999조에 따라 지급해야 합니다."})
    assert result["status"] == "partial"
    assert "제999조" not in result["summary_items"][0]["description"]
    assert result["summary_items"][0]["law_refs"] == [SOURCE]
    assert "AI 설명의 법령·판례 인용 확인" in result["missing_inputs"]


def test_verified_article_in_generated_description_is_kept():
    result = workflow.run_workflow(
        {"question": "연장근로", "reference_date": "2026-12-08"}, _tools(),
        lambda items: {1: "근로기준법 제56조의 적용 조건을 확인하세요."})
    assert result["status"] == "completed"
    assert "제56조" in result["summary_items"][0]["description"]


def test_unknown_case_number_is_rejected():
    rejected = guard.unsupported_citations("대법원 2099다123456 판결", [SOURCE], [])
    assert rejected == ["2099다123456"]


def test_graph_routes_tool_error_without_validation():
    tools = {"search_law_articles": lambda **kwargs: {
        "status": "error", "data": {}, "sources": [], "missing_inputs": [], "error": "offline"}}
    result = workflow.run_workflow({"question": "연장근로", "reference_date": "2026-12-08"}, tools)
    assert result["status"] == "failed"
    assert "AI 설명의 법령·판례 인용 확인" not in result["missing_inputs"]


import unittest


class CitationWorkflowTests(unittest.TestCase):
    def test_unverified_article(self):
        test_unverified_article_in_generated_description_is_rejected()

    def test_verified_article(self):
        test_verified_article_in_generated_description_is_kept()

    def test_unknown_case(self):
        test_unknown_case_number_is_rejected()

    def test_error_route(self):
        test_graph_routes_tool_error_without_validation()
