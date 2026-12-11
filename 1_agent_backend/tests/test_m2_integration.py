"""M2 인수인계 계약을 M1 분석 응답으로 전달하는 경계 검증."""
from __future__ import annotations

import importlib
import unittest
from unittest.mock import patch

graph = importlib.import_module("1_agent_backend.agent.graph")
contracts = importlib.import_module("1_agent_backend.schemas.contracts")

SOURCE = {"law": "근로기준법", "article": "제56조", "summary": "시험용 근거",
          "url": "https://www.law.go.kr/example", "effective_date": "2025-01-01",
          "verified": "verified"}
QUESTION = "📄 고정ＯＴ를 안내받았어요."
REQUEST = {"question": QUESTION, "reference_date": "2026-12-07", "categories": []}


def tool_response(status="success", data=None, sources=None, missing=None, error=None):
    return {"status": status, "data": data or {}, "sources": sources or [],
            "missing_inputs": missing or [], "error": error}


class M2IntegrationTests(unittest.TestCase):
    def test_issue_highlight_source_and_case_reach_response(self):
        seen = []
        issue = {"issue_id": 3, "kind": "topic", "label": "연장근로",
                 "highlights": [{"start": 2, "end": 6, "text": "고정ＯＴ"}],
                 "law_refs": [SOURCE], "law_candidates": [],
                 "clarifications": ["실제 근무시간은?"],
                 "precedents": [{"case_no": "2025다123", "summary": "시험용 요지",
                                  "url": "https://www.law.go.kr/case"}],
                 "administrative_cases": [], "case_status": "success"}
        def search(**kwargs):
            seen.append(kwargs)
            return tool_response(data={"issue_links": [issue]}, sources=[SOURCE])
        result = graph.run_agent(REQUEST, {"search_law_articles": search})
        parsed = contracts.AnalyzeResponse.model_validate(result)
        self.assertTrue(seen[0]["include_cases"])
        self.assertIn("고정OT", seen[0]["issue"])
        self.assertNotIn("📄", seen[0]["issue"])
        # M1: M2의 추가 확인 질문은 세션 이어가기가 가능하도록 partial로 표시한다.
        self.assertEqual(parsed.status, "partial")
        self.assertEqual(parsed.summary_items[0].topic_id, 3)
        self.assertEqual(parsed.summary_items[0].source_highlights[0].raw_text, "고정ＯＴ")
        self.assertEqual(parsed.issue_links[0]["highlights"][0]["start"], 2)
        self.assertEqual(parsed.precedents[0].case_no, "2025다123")

    def test_error_and_missing_input_are_not_completed(self):
        for status, expected in (("error", "failed"), ("missing_input", "needs_input")):
            with self.subTest(status=status):
                result = graph.run_agent(REQUEST, {"search_law_articles": lambda **kw:
                    tool_response(status, missing=["기준일"] if status == "missing_input" else [],
                                  error="잘못된 날짜" if status == "error" else None)})
                self.assertEqual(result["status"], expected)

    def test_overtime_only_with_confirmed_conditions_and_verified_law(self):
        confirmations = {"base_salary": 2090000, "overtime_hours": 10, "employee_count": 5,
                         "ordinary_monthly_basis_hours": 209,
                         "base_salary_is_monthly_ordinary_wage": True,
                         "article_56_applies": True, "daytime_overtime_only": True,
                         "applicability_confirmed": True, "ordinary_wage_confirmed": True}
        calc = importlib.import_module("3_analytics.calc").calculate_labor
        search = lambda **kw: tool_response(data={"reference_date": "2026-12-07", "analytics_plan": {"calculations": [
            {"calc_type": "overtime", "m3_status": "limited"}]}}, sources=[SOURCE])
        with patch.object(graph, "valid_review", return_value=True):
            result = graph.run_agent({**REQUEST, "confirmed_inputs": confirmations, "review_id": "approved"},
                                     {"search_law_articles": search, "calculate_labor": calc})
        self.assertEqual(result["calculations"][0]["expected_amount"], 150000)
        with patch.object(graph, "valid_review", return_value=True):
            no_source = graph.run_agent({**REQUEST, "confirmed_inputs": confirmations,
                                         "review_id": "approved"},
                                        {"search_law_articles": lambda **kw: tool_response(
                                            data={"analytics_plan": {"calculations": [
                                                {"calc_type": "overtime", "m3_status": "limited"}]}}),
                                         "calculate_labor": calc})
        self.assertEqual(no_source["calculations"], [])

        def test_additional_note_is_sent_to_law_search():
                seen = []
        
                def search(**kwargs):
                    seen.append(kwargs)
                    return {
                        "status": "empty",
                        "data": {},
                        "sources": [],
                        "missing_inputs": [],
                        "error": None,
                    }
        
                graph.run_agent(
                    {
                        "question": "연장근로수당",
                        "additional_note": "11월에는 밤 10시 이후에도 근무했습니다.",
                        "reference_date": "2026-12-07",
                    },
                    {"search_law_articles": search},
                )
        
                assert "추가 참고사항" in seen[0]["issue"]   


if __name__ == "__main__":
    unittest.main()
