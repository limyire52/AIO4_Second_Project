"""Decision, observation, retry and streaming progress regression checks."""
from importlib import import_module
import json
from types import SimpleNamespace

from fastapi.testclient import TestClient

workflow = import_module("1_agent_backend.agent.workflow")
router = import_module("1_agent_backend.api.router")
planner = import_module("1_agent_backend.agent.action_planner")

SOURCE = {"law": "근로기준법", "article": "제56조", "summary": "검사용 근거",
          "url": "https://www.law.go.kr/example", "verified": "verified"}


def result(status, data=None, sources=None):
    return {"status": status, "data": data or {}, "sources": sources or [],
            "missing_inputs": [], "error": None}


def test_agent_reconsiders_empty_law_observation_and_retries():
    calls, events = [], []
    def search(**kwargs):
        calls.append(kwargs["issue"])
        if len(calls) == 1:
            return result("empty")
        return result("success", {"issue_links": [{"issue_id": 1, "label": "연장근로",
                                                    "law_refs": [SOURCE], "highlights": []}]}, [SOURCE])
    response = workflow.run_workflow(
        {"question": "연장근로", "reference_date": "2026-12-09"},
        {"search_law_articles": search},
        progress_callback=events.append,
    )
    assert len(calls) == 2
    assert calls[0] != calls[1]
    assert response["status"] == "completed"
    assert sum(event["stage"] == "laws" and event["status"] == "running" for event in events) == 2
    assert events[-1]["stage"] == "final"
    assert all("연장근로" not in event["message"] for event in events)


def test_empty_lookup_stops_after_one_retry():
    calls = []
    tools = {"search_law_articles": lambda **kwargs: calls.append(kwargs) or result("empty")}
    state = workflow.build_workflow().invoke({"payload": {"question": "확인", "reference_date": "2026-12-09"},
                                              "registered_tools": tools})
    response = state["response"]
    assert len(calls) == 2
    assert response["status"] == "out_of_scope"
    assert [item["status"] for item in state["observations"] if item["tool"] == "search_law_articles"] == ["empty", "empty"]
    assert any(item["reason_code"] == "retry" for item in state["decisions"])


def test_missing_uploaded_document_asks_for_input_before_law_lookup():
    calls = []
    tools = {"search_law_articles": lambda **kwargs: calls.append(kwargs) or result("success")}
    response = workflow.run_workflow({"question": "계약서 분석", "reference_date": "2026-12-09",
                                      "file_ids": ["missing-file"]}, tools)
    assert calls == []
    assert response["status"] == "needs_input"
    assert "업로드 파일 확인" in response["missing_inputs"]


def test_agent_selects_calculator_only_from_reviewed_plan(monkeypatch):
    graph = import_module("1_agent_backend.agent.graph")
    monkeypatch.setattr(graph, "valid_review", lambda review_id, payload: True)
    calls = []
    tools = {
        "search_law_articles": lambda **kwargs: result("success", {
            "issue_links": [], "analytics_plan": {"calculations": [{"calc_type": "overtime"}]}}),
        "calculate_labor": lambda **kwargs: calls.append(kwargs) or result("missing_input"),
    }
    response = workflow.run_workflow(
        {"question": "연장수당", "reference_date": "2026-12-09", "review_id": "approved"},
        tools, action_selector=lambda options, *_: "calculate" if "calculate" in options else options[0],
    )
    assert len(calls) == 1
    assert calls[0]["calc_type"] == "overtime"
    assert response["calculations"] == []


def test_unreviewed_plan_checks_conditions_but_does_not_accept_calculation():
    calls = []
    tools = {
        "search_law_articles": lambda **kwargs: result("success", {
            "issue_links": [], "analytics_plan": {"calculations": [{"calc_type": "overtime"}]}}),
        "calculate_labor": lambda **kwargs: calls.append(kwargs) or result("success"),
    }
    response = workflow.run_workflow({"question": "연장수당", "reference_date": "2026-12-09"}, tools)
    assert len(calls) == 1
    assert response["calculations"] == []


def test_stream_emits_progress_and_validated_result(monkeypatch):
    app = import_module("dev.app").app
    def fake_agent(payload, progress_callback=None):
        progress_callback({"stage": "laws", "status": "running", "message": "관련 법령·판례를 조회하고 있습니다."})
        return {"status": "needs_input", "missing_inputs": ["근무시간"]}
    monkeypatch.setattr(router.graph, "run_agent", fake_agent)
    response = TestClient(app).post("/v1/analyze/stream", json={
        "question": "계약 검토", "reference_date": "2026-12-09"})
    assert response.status_code == 200
    events = [json.loads(line) for line in response.text.splitlines()]
    assert [event["type"] for event in events] == ["progress", "result"]
    assert events[-1]["data"]["status"] == "needs_input"
    assert response.headers["cache-control"] == "no-store"


def test_planner_receives_only_allowlisted_status_codes():
    captured = {}
    def parse(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(output_parsed=planner.Decision(action="laws", reason_code="retry"))
    client = SimpleNamespace(responses=SimpleNamespace(parse=parse))
    decision = planner.choose_action(["laws", "assemble"], law_status="empty",
                                      has_plan=False, reviewed=False, retry_count=1,
                                      fallback="laws", client=client)
    assert decision.action == "laws"
    assert captured["model"] == "gpt-6.2-sol"
    assert set(json.loads(captured["input"])) == {
        "options", "law_status", "has_plan", "reviewed", "retry_count"}
    assert captured["store"] is False
