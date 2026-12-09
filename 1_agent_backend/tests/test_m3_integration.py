"""M1 upload IDs and M3 masked document facts across the API boundary."""
from __future__ import annotations

import importlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from dev.app import app

graph = importlib.import_module("1_agent_backend.agent.graph")
file_store = importlib.import_module("1_agent_backend.api.file_store")
tools_module = importlib.import_module("1_agent_backend.agent.tools")
FIXTURE = Path(__file__).resolve().parents[2] / "3_analytics" / "tests" / "fixtures" / "contract.pdf"
LAW_SOURCE = {"law": "근로기준법", "article": "제56조", "summary": "테스트 근거",
              "url": "https://www.law.go.kr/법령/근로기준법/제56조",
              "effective_date": "2026-10-08", "verified": "verified"}


def law_response(**kwargs):
    return {"status": "success", "data": {"reference_date": "2026-12-07",
            "analytics_plan": {"calculations": [{"calc_type": "overtime"}]}},
            "sources": [LAW_SOURCE], "missing_inputs": [], "error": None}


class M3IntegrationTests(unittest.TestCase):
    def test_upload_and_analyze_use_opaque_id_and_masked_facts(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"M1_UPLOAD_DIR": folder}):
            with FIXTURE.open("rb") as source:
                upload = TestClient(app).post("/v1/files", files={"file": ("contract.pdf", source, "application/pdf")})
            self.assertEqual(upload.status_code, 200)
            info = upload.json()
            self.assertEqual(info["status"], "success")
            self.assertTrue(info["masked"])
            self.assertEqual(info["kind"], "contract")
            self.assertIsNotNone(file_store.resolve_file(info["file_id"]))
            tools = tools_module.get_registered_tools()
            tools["search_law_articles"] = lambda **kwargs: {
                "status": "empty", "data": {}, "sources": [], "missing_inputs": [], "error": None,
            }
            result = graph.run_agent({
                "question": "계약서 검토", "reference_date": "2026-12-07", "file_ids": [info["file_id"]],
            }, tools)
            self.assertEqual(result["status"], "partial")
            self.assertTrue(result["summary_items"][0]["source_highlights"])
            self.assertIn("문서 개인정보 마스킹 수동 확인", result["missing_inputs"])
            self.assertFalse(result["calculations"])

    def test_path_like_file_id_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"M1_UPLOAD_DIR": folder}):
            self.assertIsNone(file_store.resolve_file("../contract.pdf"))

    def test_confirmed_document_fact_reaches_m3_calculation_with_provenance(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"M1_UPLOAD_DIR": folder}):
            file_id = "a" * 32
            (Path(folder) / f"{file_id}.pdf").write_bytes(FIXTURE.read_bytes())
            tools = tools_module.get_registered_tools()
            tools["search_law_articles"] = law_response
            request = {"question": "연장근로수당", "reference_date": "2026-12-07",
                       "file_ids": [file_id], "confirmed_inputs": {
                           "ordinary_monthly_basis_hours": 200,
                           "overtime_hours": 10,
                           "base_salary_is_monthly_ordinary_wage": True,
                           "ordinary_wage_confirmed": True,
                           "applicability_confirmed": True,
                           "article_56_applies": True,
                           "daytime_overtime_only": True,
                           "confirmed_fact_fields": ["monthly_salary"],
                       }}
            pending = graph.run_agent(request, tools)
            self.assertFalse(pending["calculations"])
            self.assertIn("문서 수치 원본·개인정보 확인", pending["missing_inputs"])
            request["confirmed_inputs"].update(
                document_review_confirmed=True, privacy_review_confirmed=True,
            )
            untrusted = graph.run_agent(request, tools)
            self.assertFalse(untrusted["calculations"])
            self.assertIn("승인된 검토 기록 필요", untrusted["missing_inputs"])
            request["review_id"] = "approved"
            with patch.object(graph, "valid_review", return_value=True):
                result = graph.run_agent(request, tools)
            self.assertEqual(result["calculations"][0]["expected_amount"], 187500)
            self.assertEqual(result["calculations"][0]["document_evidence"][0]["field"], "monthly_salary")
            self.assertEqual(result["calculations"][0]["law_refs"][0]["article"], "제56조")
            self.assertTrue(result["calculations"][0]["formula"])
            self.assertTrue(result["documents"][0]["contract_review"])

    def test_spoofed_law_result_cannot_authorize_calculation(self):
        tools = tools_module.get_registered_tools()
        tools["search_law_articles"] = lambda **kwargs: {
            **law_response(), "sources": [],
        }
        result = graph.run_agent({"question": "연장근로수당", "reference_date": "2026-12-07",
                                  "confirmed_inputs": {"ordinary_hourly_wage": 10000,
                                  "overtime_hours": 10, "ordinary_wage_confirmed": True,
                                  "applicability_confirmed": True, "article_56_applies": True,
                                  "daytime_overtime_only": True,
                                  "law_result": law_response()}}, tools)
        self.assertFalse(result["calculations"])
        self.assertTrue(any("law_result.sources" in item for item in result["missing_inputs"]))

    def test_all_m3_calculation_types_use_m2_verified_source(self):
        cases = [
            ("minwage", "최저임금법", "제6조", 2156880, {
                "included_wage": 2000000, "minimum_wage_basis_hours": 209,
                "minimum_wage_rate_confirmed": True, "included_wage_scope_confirmed": True,
                "minimum_wage_hours_confirmed": True, "single_rate_period_confirmed": True,
            }),
            ("annual", "근로기준법", "제60조", 280000, {
                "unused_days": "3.5", "daily_leave_wage": 80000,
                "unused_leave_payable_confirmed": True, "daily_wage_basis_confirmed": True,
            }),
            ("employer_injury_compensation", "근로기준법", "제79조", 240000, {
                "average_daily_wage": 100000, "paid_daily_wage": 20000,
                "compensation_days": 5, "article_79_applies": True,
                "average_wage_confirmed": True, "no_duplicate_compensation_confirmed": True,
                "compensation_days_confirmed": True,
            }),
        ]
        for kind, law_name, article, expected, values in cases:
            with self.subTest(calc_type=kind):
                source = {**LAW_SOURCE, "law": law_name, "article": article}
                tools = tools_module.get_registered_tools()
                tools["search_law_articles"] = lambda **kwargs: {
                    "status": "success", "data": {"reference_date": "2026-12-07",
                    "analytics_plan": {"calculations": [{"calc_type": kind, "m3_status": "pending"}]}},
                    "sources": [source], "missing_inputs": [], "error": None,
                }
                with patch.object(graph, "valid_review", return_value=True):
                    result = graph.run_agent({"question": kind, "reference_date": "2026-12-07",
                        "confirmed_inputs": {"applicability_confirmed": True, **values},
                        "review_id": "approved"}, tools)
                self.assertEqual(result["calculations"][0]["expected_amount"], expected)

    def test_sickness_insurance_plan_is_not_employer_compensation(self):
        tools = tools_module.get_registered_tools()
        tools["search_law_articles"] = lambda **kwargs: {
            "status": "success", "data": {"reference_date": "2026-12-07",
            "analytics_plan": {"calculations": [{"calc_type": "injury"}]}},
            "sources": [{**LAW_SOURCE, "law": "산업재해보상보험법", "article": "제52조"}],
            "missing_inputs": [], "error": None,
        }
        result = graph.run_agent({"question": "산재 휴업급여", "reference_date": "2026-12-07",
            "confirmed_inputs": {"applicability_confirmed": True}}, tools)
        self.assertFalse(result["calculations"])
        self.assertIn("산재보험 휴업급여 계산은 현재 지원하지 않습니다", result["missing_inputs"])


if __name__ == "__main__":
    unittest.main()
