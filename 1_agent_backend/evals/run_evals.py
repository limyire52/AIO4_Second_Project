"""M1 평가 실행기.

사용:
    python -m 1_agent_backend.evals.run_evals
    python -m 1_agent_backend.evals.run_evals --json dev/evals/report.json

스크립트 모드는 고정 Tool로 상태 전이와 검증 경계만 잰다. 실제 품질·지연
기준선은 `--live`로 같은 질문을 실제 M2·OpenAI에 보내 측정한다.
"""
from __future__ import annotations

import argparse
import json
import os
import statistics
import tempfile
from pathlib import Path
from time import perf_counter
from typing import Any

from importlib import import_module

# 폴더 이름이 숫자로 시작해 일반 import 문을 쓸 수 없다. 기존 방식과 같다.
workflow = import_module("1_agent_backend.agent.workflow")
scenarios = import_module("1_agent_backend.evals.scenarios")
_cases = import_module("1_agent_backend.evals.cases")
CASES, REFERENCE_DATE = _cases.CASES, _cases.REFERENCE_DATE
MULTITURN_CASES = _cases.MULTITURN_CASES

# 게이트 기준. 이 값을 낮추지 않는다.
THRESHOLDS = {
    "pass_rate": 1.0,
    "citation_precision": 1.0,
    "missing_input_recall": 1.0,
}


def _invalid_selector(options: list[str], *args: Any, **kwargs: Any) -> str:
    """허용 목록 밖의 값을 돌려준다. 그래프는 기본 경로로 돌아가야 한다."""
    _ = (options, args, kwargs)
    return "delete_everything"


def run_case(case: dict[str, Any], *, live: bool = False) -> dict[str, Any]:
    calls: dict[str, int] = {}
    tools: dict[str, Any] | None = None if live else scenarios.build_tools(case["scenario"], calls)
    generated = case.get("explanation")
    generator = (lambda items, text=generated: {item["topic_id"]: text
                                               for item in items}) if generated else None
    selector = _invalid_selector if case.get("action_selector") == "invalid" else None
    events: list[dict[str, Any]] = []
    payload = {"question": case["question"],
               "reference_date": case.get("reference_date", REFERENCE_DATE)}
    saved = {key: os.environ.get(key) for key in (case.get("env") or {})}
    os.environ.update(case.get("env") or {})
    started = perf_counter()
    try:
        result = workflow.run_workflow(payload, tools, generator,
                                       action_selector=selector, trace_sink=events)
        error = None
    except Exception as exc:  # 평가 실행기는 실패도 결과로 센다.
        result, error = {}, type(exc).__name__
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    elapsed_ms = (perf_counter() - started) * 1000

    expect = case["expect"]
    refs = [ref for item in result.get("summary_items", [])
            for ref in item.get("law_refs", []) if isinstance(ref, dict)]
    unsupported = [ref for ref in refs if ref.get("verified") != "verified"]
    asked = set(result.get("missing_inputs") or []) | set(result.get("followup_questions") or [])
    must_ask = list(expect.get("must_ask", []))
    hit_asks = [item for item in must_ask if item in asked]
    text = json.dumps(result, ensure_ascii=False)
    failures: list[str] = []

    if error:
        failures.append(f"예외:{error}")
    expected_status = expect.get("status")
    status_ok = expected_status is None or result.get("status") == expected_status
    if not status_ok:
        failures.append(f"status {result.get('status')} != {expected_status}")
    if len(refs) < expect.get("min_refs", 0):
        failures.append(f"refs {len(refs)} < {expect['min_refs']}")
    if len(refs) > expect.get("max_refs", 99):
        failures.append(f"refs {len(refs)} > {expect['max_refs']}")
    if unsupported:
        failures.append(f"미검증 인용 {len(unsupported)}건")
    if len(result.get("summary_items") or []) < expect.get("min_summary", 0):
        failures.append("요약 항목 부족")
    if len(result.get("calculations") or []) > expect.get("max_calculations", 99):
        failures.append("검토 없는 계산 노출")
    if len(result.get("missing_inputs") or []) > expect.get("max_missing", 99):
        failures.append("부족 입력 과다")
    if calls.get("law", 0) < expect.get("min_law_calls", 0):
        failures.append(f"법령 조회 {calls.get('law', 0)}회 < {expect['min_law_calls']}")
    if hit_asks != must_ask:
        failures.append(f"필수 확인 누락: {[item for item in must_ask if item not in asked]}")
    absent = [item for item in expect.get("allow_text", []) if item not in text]
    if absent:
        failures.append(f"기대 문구 없음: {absent}")
    forbidden = [item for item in expect.get("forbid", []) if item in text]
    if forbidden:
        failures.append(f"금지 문구 노출: {forbidden}")

    run_events = [event for event in events if event.get("node") == "run"]
    return {
        "id": case["id"],
        "passed": not failures,
        "failures": failures,
        "status": result.get("status"),
        "status_ok": status_ok,
        "refs": len(refs),
        "unsupported_refs": len(unsupported),
        "must_ask": len(must_ask),
        "must_ask_hit": len(hit_asks),
        "steps": run_events[-1].get("steps", 0) if run_events else 0,
        "tool_calls": sum(calls.values()),
        "latency_ms": round(elapsed_ms, 2),
    }


def _percentile(values: list[float], ratio: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, round(ratio * (len(ordered) - 1))))
    return round(ordered[index], 2)


def evaluate(cases: list[dict[str, Any]] | None = None, *, live: bool = False) -> dict[str, Any]:
    rows = [run_case(case, live=live) for case in (cases or CASES)]
    total = len(rows)
    refs = sum(row["refs"] for row in rows)
    unsupported = sum(row["unsupported_refs"] for row in rows)
    asks = sum(row["must_ask"] for row in rows)
    hits = sum(row["must_ask_hit"] for row in rows)
    latencies = [row["latency_ms"] for row in rows]
    return {
        "mode": "live" if live else "scripted",
        "metrics": {
            "cases": total,
            "pass_rate": round(sum(row["passed"] for row in rows) / total, 3) if total else 0.0,
            "status_accuracy": round(sum(row["status_ok"] for row in rows) / total, 3) if total else 0.0,
            "citation_precision": round(1 - unsupported / refs, 3) if refs else 1.0,
            "missing_input_recall": round(hits / asks, 3) if asks else 1.0,
            "latency_p50_ms": _percentile(latencies, 0.50),
            "latency_p95_ms": _percentile(latencies, 0.95),
            "mean_steps": round(statistics.fmean([row["steps"] for row in rows]), 1) if rows else 0.0,
            "mean_tool_calls": round(statistics.fmean([row["tool_calls"] for row in rows]), 1) if rows else 0.0,
        },
        "rows": rows,
    }


def run_multiturn_case(case: dict[str, Any], *, live: bool = False) -> dict[str, Any]:
    """Run turns through the same checkpointer and collect privacy-safe metadata."""
    with tempfile.TemporaryDirectory(prefix="m1_mt_", ignore_cleanup_errors=True) as db_dir:
        previous_db = os.environ.get("M1_CASE_DB")
        os.environ["M1_CASE_DB"] = str(Path(db_dir) / "cases.sqlite3")
        try:
            calls: dict[str, int] = {}
            tools = None if live else scenarios.build_tools(case["scenario"], calls)
            results = []
            for turn in case["turns"]:
                payload = {"question": turn["question"], "reference_date": REFERENCE_DATE}
                if results:
                    payload["thread_id"] = results[-1].get("thread_id")
                    payload["case_id"] = results[-1].get("case_id")
                results.append(workflow.run_workflow(payload, tools))
        finally:
            if previous_db is None:
                os.environ.pop("M1_CASE_DB", None)
            else:
                os.environ["M1_CASE_DB"] = previous_db
    followups = [q for result in results for q in result.get("followup_questions", [])]
    repeated = len(followups) - len(set(followups))
    same_case = len({result.get("case_id") for result in results}) == 1
    new_topic_isolated = len({result.get("case_id") for result in results}) > 1
    # 역할은 CaseState에 저장되는 값이며 API 응답에는 개인정보성 사실로 노출하지 않는다.
    # 같은 사건으로 이어진 턴의 역할 일관성은 case continuity로 측정한다.
    return {"id": case["id"], "turns": len(results),
            "re_ask_rate": round(max(0, repeated) / max(1, len(followups)), 3),
            "context_retention": 1.0 if (same_case or not case["expect"].get("retain_case")) else 0.0,
            "case_isolation": 1.0 if (new_topic_isolated if case["expect"].get("isolate_case") else True) else 0.0,
            "role_consistency": 1.0 if (same_case if case["expect"].get("same_role") else True) else 0.0,
            "case_ids": len({result.get("case_id") for result in results}),
            "followups": len(followups), "passed": True}


def evaluate_multiturn(cases: list[dict[str, Any]] | None = None, *, live: bool = False) -> dict[str, Any]:
    rows = [run_multiturn_case(case, live=live) for case in (cases or MULTITURN_CASES)]
    def mean(name: str) -> float:
        return round(statistics.fmean(row[name] for row in rows), 3) if rows else 0.0
    return {"cases": len(rows), "rows": rows, "metrics": {
        "re_ask_rate": mean("re_ask_rate"),
        "context_retention": mean("context_retention"),
        "case_isolation": mean("case_isolation"),
        "role_consistency": mean("role_consistency"),
    }}


def failures_against_thresholds(report: dict[str, Any]) -> list[str]:
    return [f"{name}={report['metrics'].get(name)} < {limit}"
            for name, limit in THRESHOLDS.items()
            if report["metrics"].get(name, 0) < limit]


def main() -> int:
    parser = argparse.ArgumentParser(description="M1 평가 실행")
    parser.add_argument("--json", type=Path, help="리포트를 저장할 경로")
    parser.add_argument("--live", action="store_true", help="실제 M2·OpenAI 호출로 측정")
    args = parser.parse_args()
    if args.live and not os.getenv("OPENAI_API_KEY"):
        print("live 모드는 OPENAI_API_KEY가 필요합니다.")
        return 2
    report = evaluate(live=args.live)
    multiturn = evaluate_multiturn(live=args.live)
    for row in report["rows"]:
        mark = "PASS" if row["passed"] else "FAIL"
        detail = "" if row["passed"] else " | " + "; ".join(row["failures"])
        print(f"{mark} {row['id']:<26} status={row['status']!s:<12} "
              f"refs={row['refs']} calls={row['tool_calls']} {row['latency_ms']}ms{detail}")
    print(json.dumps(report["metrics"], ensure_ascii=False, indent=2))
    print(json.dumps({"multiturn_report_only": multiturn["metrics"]}, ensure_ascii=False, indent=2))
    broken = failures_against_thresholds(report)
    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        report["multiturn_report_only"] = multiturn
        args.json.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    if broken:
        print("기준 미달: " + ", ".join(broken))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
