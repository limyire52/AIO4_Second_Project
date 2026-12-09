"""Matched P3 results keep citations, document facts and calculations tied to one issue."""
from __future__ import annotations

import importlib
import unittest


matcher = importlib.import_module("1_agent_backend.agent.matched_results")
contracts = importlib.import_module("1_agent_backend.schemas.contracts")
graph = importlib.import_module("1_agent_backend.agent.graph")


class MatchedResultsTests(unittest.TestCase):
    def test_verified_issue_joins_only_relevant_fact_and_calculation(self):
        question = "연장수당이 적습니다"
        ref = {"law": "근로기준법", "article": "제56조", "summary": "원문 발췌",
               "url": "https://www.law.go.kr/법령/근로기준법/제56조", "verified": "verified"}
        issues = [{"issue_id": 7, "label": "연장근로수당", "law_refs": [ref],
                   "highlights": [{"start": 0, "end": 4, "text": "연장수당"}]}]
        documents = [{"file_id": "file1", "masked": True, "location_basis": "pdf_page", "facts": [
            {"field": "overtime_pay", "raw_text": "연장수당 240,000원", "page": 1},
            {"field": "contract_period", "raw_text": "계약기간 1년", "page": 1},
        ]}]
        calculations = [{"calc_type": "overtime", "expected_amount": 300000,
                         "law_refs": [ref], "document_evidence": [{"field": "monthly_salary", "page": 1}]}]
        result = matcher.match_results(issues, [{"topic_id": 7, "title": "연장근로수당 확인",
                "description": "조건 확인 필요", "severity": "warning"}], documents, calculations, question)
        self.assertEqual(result[0]["law_refs"][0]["article"], "제56조")
        self.assertEqual(result[0]["question_spans"][0]["text"], "연장수당")
        self.assertEqual([fact["field"] for fact in result[0]["document_evidence"]], ["overtime_pay"])
        self.assertEqual(result[0]["calculations"][0]["expected_amount"], 300000)
        contracts.AnalyzeResponse.model_validate({"status": "partial", "matched_issues": result})

    def test_unverified_or_mismatched_sources_do_not_join(self):
        issue = {"issue_id": 1, "label": "연장근로수당", "highlights": [
            {"start": 0, "end": 4, "text": "틀린문구"}], "law_refs": [
            {"law": "근로기준법", "article": "제56조 제1항", "url": "https://example.com", "verified": "verified"}]}
        result = matcher.match_results([issue], [], [{"file_id": "x", "masked": True, "facts": [
            {"field": "overtime_pay", "raw_text": "연장수당 1원", "page": 1}]}], [], "연장수당")
        self.assertEqual(result[0]["law_refs"], [])
        self.assertEqual(result[0]["question_spans"], [])
        self.assertEqual(result[0]["document_evidence"], [])

    def test_payslip_missing_item_has_no_invented_page(self):
        ref = {"law": "근로기준법", "article": "제48조", "url": "https://www.law.go.kr/법령/근로기준법/제48조", "verified": "verified"}
        document = {"file_id": "payslip", "kind": "payslip", "masked": True, "facts": [], "payslip_review": {
            "applied": True, "items": [{"field": "calculation_method", "label": "임금 계산방법",
              "status": "missing", "message": "기재를 찾지 못했습니다.", "evidence": []}]}}
        result = matcher.match_results([{"issue_id": 2, "label": "임금명세서", "law_refs": [ref]}],
                                       [], [document], [], "질문")
        self.assertEqual(result[0]["document_checks"][0]["evidence"], [])
        self.assertEqual(result[0]["document_evidence"], [])

    def test_graph_exposes_matched_issue_and_exact_question_span(self):
        question = "연장수당 확인"
        ref = {"law": "근로기준법", "article": "제56조", "summary": "시험용",
               "url": "https://www.law.go.kr/법령/근로기준법/제56조", "verified": "verified"}
        issue = {"issue_id": 4, "label": "연장수당", "law_refs": [ref],
                 "highlights": [{"start": 0, "end": 4, "text": "연장수당"}]}
        response = {"status": "success", "data": {"issue_links": [issue]}, "sources": [ref],
                    "missing_inputs": [], "error": None}
        result = graph.run_agent({"question": question, "reference_date": "2026-12-08"},
                                 {"search_law_articles": lambda **kwargs: response})
        self.assertEqual(result["highlight_text"], question)
        self.assertEqual(result["matched_issues"][0]["question_spans"][0]["text"], "연장수당")
        self.assertEqual(result["matched_issues"][0]["law_refs"][0]["article"], "제56조")


if __name__ == "__main__":
    unittest.main()
