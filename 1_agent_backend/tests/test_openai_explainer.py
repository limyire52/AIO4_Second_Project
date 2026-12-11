"""M1 OpenAI 경계에서 키 로딩과 전송 자료 범위를 검증한다."""
from __future__ import annotations

import importlib
import json
import os
import unittest
from types import SimpleNamespace
from unittest.mock import patch

explainer = importlib.import_module("1_agent_backend.agent.openai_explainer")
graph = importlib.import_module("1_agent_backend.agent.graph")

SOURCE = {"law": "근로기준법", "article": "제56조", "summary": "공개 법령 시험 근거",
          "effective_date": "2025-01-01", "url": "https://www.law.go.kr/example",
          "verified": "verified"}


class FakeResponses:
    def __init__(self, items):
        self.items = items
        self.kwargs = None

    def parse(self, **kwargs):
        self.kwargs = kwargs
        return SimpleNamespace(output_parsed=explainer.ExplanationBatch(items=self.items))


class OpenAIExplainerTests(unittest.TestCase):
    def test_only_verified_public_sources_are_sent(self):
        responses = FakeResponses([{"issue_id": 7, "description": "적용 조건을 확인하세요."}])
        summaries = [{"topic_id": 7, "title": "연장근로", "law_refs": [SOURCE,
            {"law": "가짜법", "article": "제1조", "verified": "unknown"}],
            "source_highlights": [{"raw_text": "민감한 사용자 질문"}]}]
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-only", "OPENAI_MODEL": "test-model"}):
            result = explainer.generate_explanations(summaries, SimpleNamespace(responses=responses))
        sent = json.loads(responses.kwargs["input"])
        self.assertEqual(result, {7: "적용 조건을 확인하세요."})
        self.assertEqual(responses.kwargs["model"], "test-model")
        self.assertFalse(responses.kwargs["store"])
        self.assertEqual(sent["issues"][0]["sources"][0]["article"], "제56조")
        self.assertNotIn("민감한 사용자 질문", responses.kwargs["input"])
        self.assertNotIn("가짜법", responses.kwargs["input"])

    def test_incomplete_model_output_is_rejected(self):
        summaries = [{"topic_id": 7, "title": "연장근로", "law_refs": [SOURCE]}]
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-only"}):
            with self.assertRaises(ValueError):
                explainer.generate_explanations(summaries, SimpleNamespace(responses=FakeResponses([])))

    def test_graph_uses_explanation_and_keeps_original_source(self):
        issue = {"issue_id": 7, "label": "연장근로", "law_refs": [SOURCE], "highlights": []}
        tools = {"search_law_articles": lambda **kwargs: {
            "status": "success", "data": {"issue_links": [issue]}, "sources": [SOURCE],
            "missing_inputs": [], "error": None}}
        request = {"question": "연장근로", "reference_date": "2026-12-07"}
        result = graph.run_agent(request, tools, lambda items: {7: "확인된 조건을 살펴보세요."})
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["summary_items"][0]["description"], "확인된 조건을 살펴보세요.")
        self.assertEqual(result["summary_items"][0]["law_refs"], [SOURCE])
        failed = graph.run_agent(request, tools, lambda items: (_ for _ in ()).throw(RuntimeError("secret")))
        self.assertEqual(failed["status"], "partial")
        self.assertIn("AI 설명 생성 확인", failed["missing_inputs"])
        self.assertEqual(failed["summary_items"][0]["law_refs"], [SOURCE])

    def test_additional_note_legal_topic_is_sent_to_law_search(self):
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

        assert "야간근로" in seen[0]["issue"]
        assert "11월" not in seen[0]["issue"]
        assert "10시" not in seen[0]["issue"]


if __name__ == "__main__":
    unittest.main()
