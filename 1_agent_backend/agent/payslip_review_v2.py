"""Optional payslip-only LangGraph branch; failures return to the existing path."""
from __future__ import annotations

import logging
import os
import re
from importlib import import_module
from typing import Any

from .payslip_checks import run_checks, premium_shortage_with_meal, check_totals, check_required_fields
from .law_query import allowed_categories

logger = logging.getLogger(__name__)
FINAL_NOTE = "이 결과는 참고용이며, 정확한 판단은 노무사 또는 고용노동부(1350) 상담을 권합니다."


def eligible(state: dict[str, Any]) -> bool:
    if os.getenv("PAYSLIP_REVIEW_V2", "true").lower() in {"0", "false", "off", "no"}:
        return False
    documents = state.get("documents") or {}
    if len(documents) != 1 or next(iter(documents.values())).data.get("kind") != "payslip":
        return False
    data = next(iter(documents.values())).data
    if not (data.get("masked_pages") or (data.get("statement_details") or {}).get("line_items")):
        return False
    question = state.get("payload", {}).get("_latest_answer") or state.get("question_purpose") or ""
    if not re.search(r"확인|검토|점검|문제|봐줘|분석|(?:항목별|표로).{0,12}정리|정리.{0,12}(?:항목별|표로)", question):
        return False
    return not re.search(r"주휴수당|퇴직금|연차|해고|산재", question)


def _verified_refs(state: dict[str, Any]) -> list[dict]:
    lookup = (state.get("tools") or {}).get("search_law_articles")
    if lookup is None:
        return []
    refs = []
    for issue in ("근로기준법 제48조 제2항 임금명세서", "근로기준법 제56조 가산수당", "최저임금법 제6조"):
        try:
            result = lookup(issue=issue, reference_date=state["payload"].get("reference_date") or "",
                            categories=allowed_categories(state["payload"].get("categories")), include_cases=False)
            refs.extend(ref for entry in (result.get("data") or {}).get("issue_links", [])
                        for ref in entry.get("law_refs", []) if ref.get("verified") == "verified")
        except Exception:
            logger.exception("임금명세서 법령 조회 실패: issue=%s", issue)
    return list({(ref.get("law"), ref.get("article"), ref.get("url")): ref for ref in refs}.values())


def review(state: dict[str, Any]) -> dict[str, Any]:
    file_id, document = next(iter(state["documents"].items()))
    extractor = import_module("3_analytics.payslip_v2.extractor")
    parsed = extractor.extract_payslip(document.model_dump())
    question = state.get("payload", {}).get("_latest_answer") or state.get("question_purpose") or ""
    summary_only = bool(re.search(r"(?:항목별|표로).{0,12}정리|정리.{0,12}(?:항목별|표로)", question)) and not bool(
        re.search(r"확인|검토|점검|문제|봐줘|분석|위반|적법", question))
    workplace = getattr(state.get("case"), "work_conditions", {}) or {}
    source = "".join(document.data.get("masked_pages") or [])
    workplace_size = "5인 미만" if re.search(r"5\s*인\s*미만", source) else workplace.get("workplace_size")
    period = (parsed.get("기본정보") or {}).get("귀속연월") or ""
    if summary_only:
        rows = []
    elif parsed["추출신뢰도"] == "low":
        rows = check_totals(parsed)
    elif period[:4] not in {"2025", "2026"}:
        rows = check_totals(parsed) + check_required_fields(parsed)
        rows.append({"구분": "확인필요", "항목": "귀속연월", "명세서값": period or "미확인",
                     "기준값": "적용 연월", "판단": "해당 연도의 요율과 최저임금을 확인하려면 귀속연월이 필요합니다.",
                     "근거법령": "근로기준법 제48조 제2항", "차액": None})
    else:
        rows = run_checks(parsed, workplace_size)
    violations = sum(row["구분"] == "위반" for row in rows)
    uncertain = sum(row["구분"] == "확인필요" for row in rows)
    headline = ("급여명세서의 지급·공제 항목을 정리했습니다." if summary_only else
                f"법 위반 소지 {violations}건, 확인 필요 {uncertain}건이 있습니다." if
                parsed["추출신뢰도"] == "high" else
                f"급여명세서에서 지급 {len(parsed['지급'])}개·공제 {len(parsed['공제'])}개 항목을 읽었고, 합계 확인이 필요합니다.")
    warning = ("명세서 일부를 정확히 읽지 못했습니다(" + ", ".join(parsed["불일치합계"]) + ")." if
               parsed["추출신뢰도"] == "low" else None)
    shortage = sum(row["차액"] or 0 for row in rows if row["구분"] == "위반" and
                   row["항목"] in {"연장근로수당", "야간근로수당", "휴일근로수당"})
    meal_question = next((row["판단"] for row in rows if row["항목"] == "고정수당의 통상임금 산입"), None)
    follow_up = ("명세서의 지급액계·공제액계·실지급액을 확인해 주실 수 있나요?" if warning else
                 "귀속연월이 언제인가요?" if not period else
                 "식대가 전 직원에게 동일하게 지급되나요?" if meal_question else None)
    refs = [] if summary_only else _verified_refs(state)
    source_items = (document.data.get("statement_details") or {}).get("line_items") or []
    evidence = []
    for side in ("지급", "공제"):
        for item in parsed[side]:
            source = next((entry for entry in source_items if entry.get("category") == side and
                           entry.get("name") == item["항목"] and
                           str(entry.get("amount", "")).replace(",", "") == str(item["금액"])), None)
            evidence.append({"file_id": file_id, "field": side, "value": item["금액"],
                             "raw_text": f"{item['항목']} {item['금액']:,}원",
                             "page": source.get("page") if source else None})
    response = dict(state["response"])
    response.update(status="completed", answer=headline, missing_inputs=[], followup_questions=[],
                    payslip_review_v2={"headline": headline, "rows": rows, "warning": warning,
                                       "summary_only": summary_only,
                                       "follow_up": follow_up,
                                       "items": {"지급": parsed["지급"], "공제": parsed["공제"],
                                                 "지급액계": parsed["지급액계"], "공제액계": parsed["공제액계"],
                                                 "실지급액": parsed["실지급액"]},
                                       "details": {"evidence": evidence, "laws": refs,
                                                   "estimated_shortage": shortage,
                                                   "estimated_shortage_with_meal": premium_shortage_with_meal(parsed) if
                                                       parsed["추출신뢰도"] == "high" and period[:4] in {"2025", "2026"} else None,
                                                   "formulas": parsed["산출식"]},
                                       "final_note": FINAL_NOTE},
                    matched_issues=[{"issue_id": 1, "title": "임금명세서 점검", "law_refs": refs,
                                     "document_evidence": evidence}])
    return response
