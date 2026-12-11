"""M1 품질 게이트 — 평가 기준을 통과하지 못하면 실패한다.

프롬프트·모델·그래프를 바꾼 뒤 이 테스트가 통과해야 한다.
"""
from __future__ import annotations

import importlib

cases = importlib.import_module("1_agent_backend.evals.cases")
runner = importlib.import_module("1_agent_backend.evals.run_evals")
trace = importlib.import_module("1_agent_backend.agent.trace")
workflow = importlib.import_module("1_agent_backend.agent.workflow")


def test_eval_thresholds_hold():
    report = runner.evaluate(cases.CASES)
    failed = [row["id"] for row in report["rows"] if not row["passed"]]
    assert failed == [], f"평가 실패: {failed} / {report['rows']}"
    assert runner.failures_against_thresholds(report) == []


def test_every_run_keeps_a_trace_without_text():
    events: list[dict] = []
    workflow.run_workflow({"question": "연장근로수당", "reference_date": "2026-12-08"},
                          {"search_law_articles": lambda **kwargs: {
                              "status": "empty", "data": {}, "sources": [],
                              "missing_inputs": [], "error": None}}, trace_sink=events)
    assert events, "추적 이벤트가 없습니다"
    assert all(event.get("run_id") for event in events)
    nodes = {event["node"] for event in events}
    assert {"prepare", "understand", "laws", "run"} <= nodes
    assert "연장근로수당" not in str(events)
    assert all(set(event) <= {"ts", "run_id", "node", "status", "duration_ms", "steps",
                              "tools", "last_tool", "response_status", "summary_items",
                              "calculations", "missing_inputs", "documents"} for event in events)


def test_trace_can_be_disabled(monkeypatch, tmp_path):
    monkeypatch.setenv("M1_TRACE", "off")
    trace._FOLDER_CACHE.clear()
    events: list[dict] = []
    workflow.run_workflow({"question": "연장근로수당", "reference_date": "2026-12-08"},
                          {"search_law_articles": lambda **kwargs: {
                              "status": "empty", "data": {}, "sources": [],
                              "missing_inputs": [], "error": None}}, trace_sink=events)
    assert events, "메모리 수집은 꺼진 상태에서도 동작해야 합니다"
    assert list(tmp_path.iterdir()) == []
