"""User narrative and document evidence enter grounded issue assessments."""
from __future__ import annotations

import importlib
import unittest
from pathlib import Path
from unittest.mock import patch


graph = importlib.import_module("1_agent_backend.agent.graph")
narrative = importlib.import_module("1_agent_backend.agent.narrative_facts")
matcher = importlib.import_module("1_agent_backend.agent.matched_results")
m3_extract = importlib.import_module("3_analytics.extract")
m3_calc = importlib.import_module("3_analytics.calc")
REF = {"law": "근로기준법", "article": "제48조", "summary": "명세서 조항",
       "url": "https://www.law.go.kr/법령/근로기준법/제48조", "verified": "verified",
       "effective_date": "2025-01-01"}


class AssessmentFlowTests(unittest.TestCase):
    def test_flattened_payslip_table_is_a_review_candidate(self):
        text = "2025년 9월 명세서\n기본급\n2,500,000\n공제합계\n200,000\n지급합계\n2,300,000"
        result = m3_extract._result([text], ["text"], [])
        self.assertEqual(result["data"]["kind"], "payslip")
        base = next(f for f in result["data"]["facts"] if f["field"] == "base_salary")
        self.assertEqual(base["value"], "2500000")
        self.assertTrue(base["needs_review"])

    def test_text_facts_are_candidates_with_exact_spans(self):
        text = "직원 12명이고 연장근로 20시간, 기본급은 250만원, 연장수당은 24만원입니다."
        facts = narrative.extract_narrative_facts(text)
        by_field = {fact["field"]: fact for fact in facts}
        self.assertEqual(by_field["employee_count"]["value"], 12)
        self.assertEqual(by_field["overtime_hours"]["value"], 20)
        self.assertEqual(by_field["monthly_salary"]["value"], 2500000)
        self.assertEqual(by_field["overtime_pay"]["value"], 240000)
        self.assertTrue(all(text[f["start"]:f["end"]] == f["raw_text"] and f["needs_confirmation"] for f in facts))

    def test_document_kind_adds_law_topic_without_sending_document_text(self):
        seen = []
        document = {"kind": "payslip", "masked": True, "facts": [{
            "field": "base_salary", "value": "2500000", "unit": "원", "raw_text": "기본급\n2500000",
            "page": 1, "needs_review": True}], "payslip_review": {"applied": True, "items": []},
            "privacy_review_required": True, "source_format": "pdf", "location_basis": "pdf_page"}
        issue = {"issue_id": 1, "label": "임금명세서", "law_refs": [REF],
                 "highlights": [{"start": 0, "end": 4, "text": "명세서"}]}
        def search(**kwargs):
            seen.append(kwargs["issue"])
            return {"status": "success", "data": {"issue_links": [issue]}, "sources": [REF],
                    "missing_inputs": [], "error": None}
        tools = {"extract_document_facts": lambda **kwargs: {"status": "success", "data": document,
                 "sources": [], "missing_inputs": [], "error": None}, "search_law_articles": search}
        with patch.object(graph, "resolve_file", return_value=Path("document.pdf")):
            result = graph.run_agent({"question": "명세서 내용 분석해주세요", "reference_date": "2026-12-08",
                                      "file_ids": ["f" * 32]}, tools)
        self.assertIn("급여명세서", seen[0])
        self.assertNotIn("2500000", seen[0])
        self.assertEqual(result["matched_issues"][0]["law_refs"][0]["article"], "제48조")
        self.assertEqual(result["matched_issues"][0]["document_evidence"][0]["field"], "base_salary")
        self.assertEqual(result["overall_assessment"], "needs_review")

    def test_paid_comparison_requires_matched_verified_calculation(self):
        ref = {**REF, "article": "제56조"}
        issue = {"issue_id": 1, "label": "연장수당", "law_refs": [ref]}
        calc = {"law_refs": [ref], "calc_type": "overtime", "expected_amount": 300000,
                "actual_amount": 240000}
        result = matcher.match_results([issue], [], [], [calc], "연장수당")
        self.assertEqual(result[0]["assessment"]["status"], "issue_suspected")
        calc["actual_amount"] = 300000
        result = matcher.match_results([issue], [], [], [calc], "연장수당")
        self.assertEqual(result[0]["assessment"]["status"], "no_issue_found")
        calc["actual_amount"] = None
        result = matcher.match_results([issue], [], [], [calc], "연장수당")
        self.assertEqual(result[0]["assessment"]["status"], "needs_review")

    def test_approved_m3_calculation_sets_issue_assessment(self):
        ref = {**REF, "article": "제56조", "summary": "연장근로 조항"}
        issue = {"issue_id": 1, "label": "연장근로수당", "law_refs": [ref],
                 "highlights": [{"start": 0, "end": 4, "text": "연장수당"}]}
        law = {"status": "success", "data": {"reference_date": "2026-12-08",
               "issue_links": [issue], "analytics_plan": {"calculations": [{"calc_type": "overtime"}]}},
               "sources": [ref], "missing_inputs": [], "error": None}
        request = {"question": "연장수당 24만원", "reference_date": "2026-12-08", "review_id": "approved",
                   "confirmed_inputs": {"ordinary_hourly_wage": 10000, "overtime_hours": 20,
                       "actual_paid": 240000, "actual_paid_same_scope_confirmed": True,
                       "ordinary_wage_confirmed": True, "applicability_confirmed": True,
                       "article_56_applies": True, "daytime_overtime_only": True}}
        with patch.object(graph, "valid_review", return_value=True):
            result = graph.run_agent(request, {"search_law_articles": lambda **kwargs: law,
                                               "calculate_labor": m3_calc.calculate_labor})
        self.assertEqual(result["calculations"][0]["expected_amount"], 300000)
        self.assertEqual(result["overall_assessment"], "issue_suspected")
        self.assertEqual(result["matched_issues"][0]["assessment"]["status"], "issue_suspected")

    def test_conflicting_user_and_document_values_are_not_resolved_automatically(self):
        facts = narrative.extract_narrative_facts("연장수당은 24만원입니다")
        conflicts = narrative.find_fact_conflicts(facts, [{"file_id": "a", "masked": True,
            "facts": [{"field": "overtime_pay", "value": "250000", "unit": "원"}]}])
        self.assertEqual(conflicts[0]["field"], "overtime_pay")


if __name__ == "__main__":
    unittest.main()
