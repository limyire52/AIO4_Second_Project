"""평가용 고정 Tool 시나리오.

실제 법령·판례·계산 결과를 만들지 않는다. 상태 전이와 검증 경계만 확인한다.
"""
from __future__ import annotations

from typing import Any, Callable

REF = {"law": "근로기준법", "article": "제56조", "summary": "시험용 근거",
       "url": "https://www.law.go.kr/example", "effective_date": "2025-01-01",
       "verified": "verified"}
UNVERIFIED_REF = {**REF, "verified": "unknown"}
ISSUE = {"issue_id": 1, "kind": "topic", "label": "연장근로",
         "highlights": [], "law_refs": [REF], "clarifications": []}


def _response(status: str = "success", *, data: dict | None = None,
              sources: list | None = None, missing: list | None = None,
              error: str | None = None) -> dict[str, Any]:
    return {"status": status, "data": data or {}, "sources": sources or [],
            "missing_inputs": missing or [], "error": error}


def _law_success(issue: dict | None = None, *, plan: bool = False) -> dict[str, Any]:
    data: dict[str, Any] = {"issue_links": [issue or ISSUE]}
    if plan:
        data["analytics_plan"] = {"calculations": [{"calc_type": "overtime"}]}
    return _response(data=data, sources=[REF])


def build_tools(scenario: str, calls: dict[str, int] | None = None) -> dict[str, Callable[..., dict]]:
    """시나리오 이름으로 Tool 묶음을 만든다."""
    counter = calls if calls is not None else {}
    counter.setdefault("law", 0)

    def search(issue: str, reference_date: str, categories=None, limit: int = 8,
               *, include_cases: bool = False) -> dict[str, Any]:
        _ = (issue, reference_date, categories, limit, include_cases)
        counter["law"] += 1
        if scenario == "empty":
            return _response("empty")
        if scenario == "error":
            return _response("error", error="offline")
        if scenario == "empty_then_success":
            return _response("empty") if counter["law"] == 1 else _law_success()
        if scenario == "unverified":
            return _response(data={"issue_links": [{**ISSUE, "law_refs": [UNVERIFIED_REF]}]},
                             sources=[UNVERIFIED_REF])
        if scenario == "plan":
            return _law_success(plan=True)
        return _law_success()

    def calculate(**kwargs) -> dict[str, Any]:
        _ = kwargs
        counter["calc"] = counter.get("calc", 0) + 1
        return _response("missing_input", missing=["기준급(월)"])

    return {"search_law_articles": search, "calculate_labor": calculate,
            "extract_document_facts": lambda **kwargs: _response("missing_input", missing=["문서 Tool"])}
