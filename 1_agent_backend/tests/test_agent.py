"""M1 Mock 및 주입 Tool을 이용한 Agent 상태 테스트."""
from __future__ import annotations

import importlib
import unittest

graph = importlib.import_module("1_agent_backend.agent.graph")
tools_module = importlib.import_module("1_agent_backend.agent.tools")
mock_tools = importlib.import_module("1_agent_backend.agent.mock_tools")

REQUEST = {"question": "연장근로수당을 확인하고 싶습니다", "reference_date": "2026-12-04"}


def result(status="empty", *, sources=None, data=None, missing=None, error=None):
    return {"status": status, "data": data or {}, "sources": sources or [],
            "missing_inputs": missing or [], "error": error}


class AgentTests(unittest.TestCase):
    def test_default_mock_never_claims_verified_law_or_calculation(self):
        response = graph.run_agent(REQUEST, mock_tools.get_mock_tools())
        self.assertEqual(response["status"], "out_of_scope")
        self.assertEqual(response["summary_items"], [])
        self.assertEqual(response["calculations"], [])
        self.assertIn("법률 자문이 아닙니다", response["disclaimer"])

    def test_unlinked_source_is_not_used_for_focused_question(self):
        source = {"law": "테스트법", "article": "제1조", "summary": "테스트 결과",
                  "url": "https://example.invalid/1", "verified": "verified"}
        tools = tools_module.get_registered_tools()
        tools["search_law_articles"] = lambda **kwargs: result("success", sources=[source])
        response = graph.run_agent({"question": "근로시간", "reference_date": "2026-12-04"}, tools)
        # 질문한 쟁점에 연결되지 않은 조문 출처만으로 답변을 완성하지 않는다.
        self.assertEqual(response["status"], "partial")
        self.assertEqual(response["summary_items"], [])
        self.assertNotIn("테스트법", response["answer"])

    def test_unverified_source_is_not_cited(self):
        tools = tools_module.get_registered_tools()
        tools["search_law_articles"] = lambda **kwargs: result(
            "success", sources=[{"law": "예시", "verified": "unknown"}])
        response = graph.run_agent({"question": "근로시간", "reference_date": "2026-12-04"}, tools)
        self.assertEqual(response["status"], "partial")
        self.assertEqual(response["summary_items"], [])

    def test_missing_input_and_tool_failure_are_distinct(self):
        tools = tools_module.get_registered_tools()
        tools["search_law_articles"] = lambda **kwargs: result(
            "missing_input", missing=["기준일 확인"])
        request = {"question": "근로시간", "reference_date": "2026-12-04"}
        self.assertEqual(graph.run_agent(request, tools)["status"], "needs_input")
        tools["search_law_articles"] = lambda **kwargs: result("error", error="조회 실패")
        self.assertEqual(graph.run_agent(request, tools)["status"], "failed")

    def test_invalid_tool_result_becomes_failure(self):
        tools = tools_module.get_registered_tools()
        tools["search_law_articles"] = lambda **kwargs: {"status": "invalid"}
        response = graph.run_agent({"question": "근로시간", "reference_date": "2026-12-04"}, tools)
        self.assertEqual(response["status"], "failed")

    def test_unconnected_file_is_not_given_to_calculator(self):
        seen = []
        tools = tools_module.get_registered_tools()
        tools["search_law_articles"] = mock_tools.search_law_articles
        tools["extract_document_facts"] = lambda **kwargs: result(
            "success", data={"masked": False, "facts": [{"field": "base_salary", "value": 2500000}]})
        tools["calculate_labor"] = lambda **kwargs: seen.append(kwargs["inputs"]) or result("empty")
        response = graph.run_agent({**REQUEST, "file_ids": ["file-1"]}, tools)
        self.assertEqual(seen, [])
        self.assertEqual(response["calculations"], [])
        self.assertIn("업로드 파일 확인", response["missing_inputs"])

    def test_missing_common_tool_key_is_rejected(self):
        tools = tools_module.get_registered_tools()
        tools["search_law_articles"] = lambda **kwargs: {"status": "success"}
        response = graph.run_agent({"question": "근로시간", "reference_date": "2026-12-04"}, tools)
        self.assertEqual(response["status"], "failed")

    def test_tool_exception_is_reported_as_failure(self):
        tools = tools_module.get_registered_tools()
        def broken(**kwargs):
            raise RuntimeError("private details must not reach logs")
        tools["search_law_articles"] = broken
        response = graph.run_agent({"question": "근로시간", "reference_date": "2026-12-04"}, tools)
        self.assertEqual(response["status"], "failed")

    def test_consultation_facts_capture_wage_and_workplace_size_corrections(self):
        consultation = importlib.import_module("1_agent_backend.agent.consultation")
        case = importlib.import_module("1_agent_backend.agent.case_store").new_case()
        understood = consultation.understand_case("시급은 13,000원이고 5인 이상 사업장입니다", case,
                                                   {"skill": "overtime"})
        facts = {fact.slot: fact.value for fact in understood.fact_updates}
        self.assertEqual(facts["hourly_wage"], 13000)
        self.assertEqual(facts["workplace_size"], "5_or_more")


if __name__ == "__main__":
    unittest.main()
