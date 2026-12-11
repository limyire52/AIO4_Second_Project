"""Join verified M2 issues to M3 facts and approved calculations for P3."""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse
from .term_mapping import fields_for_law_refs
from .display_language import field_label


# 문서 필드 대응은 term_mapping의 M3 표준 필드·조문 개념표를 단일 기준으로 쓴다.
NARRATIVE_FIELDS = {
    ("근로기준법", "제56조"): {"employee_count", "overtime_hours", "monthly_salary", "hourly_wage", "overtime_pay"},
    ("최저임금법", "제6조"): {"monthly_salary", "hourly_wage", "weekly_scheduled_hours"},
    ("근로기준법", "제55조"): {"weekly_scheduled_hours", "hourly_wage"},
    ("근로기준법", "제17조"): {"monthly_salary", "hourly_wage", "weekly_scheduled_hours"},
    ("근로기준법", "제50조"): {"weekly_scheduled_hours"},
}
ARTICLE = re.compile(r"^제\d+조(?:의\d+)?(?:\s+제\d+항)?$")


def _base_article(value: str) -> str:
    return value.split()[0] if isinstance(value, str) and value else ""


def _official(ref: dict[str, Any]) -> bool:
    url = urlparse(str(ref.get("url", "")))
    return (ref.get("verified") == "verified" and isinstance(ref.get("law"), str)
            and ARTICLE.fullmatch(str(ref.get("article", ""))) is not None
            and url.scheme == "https" and url.hostname in {"law.go.kr", "www.law.go.kr"})


def _refs(issue: dict[str, Any]) -> list[dict[str, Any]]:
    result = []
    for ref in issue.get("law_refs", []):
        if isinstance(ref, dict) and _official(ref):
            result.append({**{key: ref.get(key) for key in ("law", "article", "url", "effective_date")},
                           "verified": "verified"})
    return result


def _spans(issue: dict[str, Any], source_text: str) -> list[dict[str, Any]]:
    result = []
    for mark in issue.get("highlights", []):
        if not isinstance(mark, dict):
            continue
        start, end = mark.get("start"), mark.get("end")
        if (isinstance(start, int) and isinstance(end, int) and 0 <= start < end <= len(source_text)
                and source_text[start:end] == mark.get("text")):
            result.append({"start": start, "end": end, "text": mark["text"]})
    return result


def _facts(refs: list[dict[str, Any]], documents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    result, seen = [], set()
    for document in documents:
        if not document.get("masked") or not document.get("file_id"):
            continue
        allowed = fields_for_law_refs(refs, document.get("kind"))
        # M3 기본 facts와 상세 명세서의 표준 필드는 같은 출처 검증을 거친다.
        for fact in [*document.get("facts", []), *document.get("mapped_statement_items", [])]:
            if not isinstance(fact, dict) or fact.get("field") not in allowed:
                continue
            key = (document["file_id"], fact.get("page"), fact.get("field"), fact.get("raw_text"))
            if key in seen or not isinstance(fact.get("raw_text"), str) or not fact["raw_text"]:
                continue
            seen.add(key)
            result.append({"file_id": document["file_id"], "field": fact["field"],
                           "display_label": field_label(fact["field"]),
                           "page": fact.get("page"), "raw_text": fact["raw_text"],
                           "location_basis": document.get("location_basis"),
                           "needs_review": bool(fact.get("needs_review"))})
    return result


def _calculations(refs: list[dict[str, Any]], calculations: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cited = {(ref["law"], _base_article(ref["article"])) for ref in refs}
    result = []
    for index, calc in enumerate(calculations):
        calc_refs = calc.get("law_refs", [])
        if not any((ref.get("law"), _base_article(ref.get("article", ""))) in cited
                   for ref in calc_refs if isinstance(ref, dict) and _official(ref)):
            continue
        result.append({"index": index, "calc_type": calc.get("calc_type"),
                       "expected_amount": calc.get("expected_amount"),
                       "actual_amount": calc.get("actual_amount"),
                       "formula": calc.get("formula"), "assumptions": calc.get("assumptions", []),
                       "document_evidence": calc.get("document_evidence", [])})
    return result


def _checks(refs: list[dict[str, Any]], documents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    cited = {(ref["law"], _base_article(ref["article"])) for ref in refs}
    if not cited.intersection({("근로기준법", "제48조"), ("근로기준법", "제17조")}):
        return []
    result = []
    for document in documents:
        kind = document.get("kind")
        if kind == "payslip" and ("근로기준법", "제48조") in cited:
            review = document.get("payslip_review") or {}
            fields = {"wage_components", "calculation_method", "gross_pay", "payment_date"}
        elif kind == "contract" and ("근로기준법", "제17조") in cited:
            review = document.get("contract_review") or {}
            fields = {"wage_amount", "work_hours", "holidays", "annual_leave", "payday", "payment_method"}
        else:
            continue
        if not document.get("masked") or not review.get("applied"):
            continue
        for check in review.get("items", []):
            if not isinstance(check, dict) or check.get("field") not in fields:
                continue
            evidence = [entry for entry in check.get("evidence", []) if isinstance(entry, dict)]
            result.append({"file_id": document["file_id"], "field": check["field"],
                           "label": check.get("label"), "status": check.get("status"),
                           "message": check.get("message"), "needs_review": bool(check.get("needs_review")),
                           "evidence": [{"page": entry.get("page"), "raw_text": entry.get("raw_text")}
                                        for entry in evidence if isinstance(entry.get("raw_text"), str)]})
    return result


def _narrative(refs: list[dict[str, Any]], facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    allowed = set().union(*(NARRATIVE_FIELDS.get((ref["law"], _base_article(ref["article"])), set()) for ref in refs))
    return [fact for fact in facts if fact.get("field") in allowed]


def _assessment(refs: list[dict[str, Any]], checks: list[dict[str, Any]],
                calculations: list[dict[str, Any]], document_evidence: list[dict[str, Any]],
                narrative_evidence: list[dict[str, Any]], conflicts: list[dict[str, Any]]) -> dict[str, str]:
    if not refs:
        return {"status": "needs_review", "label": "법령 근거 확인 필요",
                "reason": "기준일의 공식 조문을 확인하지 못했습니다."}
    if any(conflict["field"] in {fact["field"] for fact in narrative_evidence} for conflict in conflicts):
        return {"status": "needs_review", "label": "설명과 문서의 금액 확인 필요",
                "reason": "사용자가 설명한 값과 문서에서 추출한 값이 다릅니다. 원본과 대상 기간을 확인하세요."}
    for calc in calculations:
        expected, actual = calc.get("expected_amount"), calc.get("actual_amount")
        if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
            if expected > actual:
                return {"status": "issue_suspected", "label": "지급액 차이 확인 필요",
                        "reason": f"확인된 계산액 {expected:,}원과 지급액 {actual:,}원 사이에 {expected - actual:,}원 차이가 있습니다."}
    if any(check.get("status") in {"missing", "blank", "unreadable", "needs_review"} or
           check.get("needs_review") for check in checks):
        # M1: 계약서의 근로시간 기재를 찾은 경우에도 다른 기재의 확인 필요 상태와 구분한다.
        work_hours_present = any(check.get("field") == "work_hours" and
                                 check.get("status") == "present" and not check.get("needs_review")
                                 for check in checks)
        if work_hours_present:
            return {"status": "needs_review", "label": "다른 기재 항목 확인 필요",
                    "reason": "계약서의 근로시간 기재는 찾았습니다. 다른 기재 항목은 누락·빈칸·판독 상태를 확인해야 합니다. 실제 근로시간을 판단한 결과는 아닙니다."}
        return {"status": "needs_review", "label": "기재 내용 확인 필요",
                "reason": "문서에서 일부 기재를 찾지 못했거나 판독·적용 조건의 확인이 필요합니다."}
    if any(isinstance(calc.get("expected_amount"), (int, float)) and
           isinstance(calc.get("actual_amount"), (int, float)) for calc in calculations):
        return {"status": "no_issue_found", "label": "계산 범위에서 부족액 없음",
                "reason": "확인된 같은 기간·범위의 지급액이 계산액 이상입니다."}
    # M1: 제50조에 연결된 M3 work_hours는 기재 시각 구간 후보이지 실제 근로시간 합계가 아니다.
    # 근거를 찾은 경우와 찾지 못한 경우를 구분하되 법 적용·위반 여부를 확정하지 않는다.
    if any((ref["law"], _base_article(ref["article"])) == ("근로기준법", "제50조") for ref in refs):
        work_hours = [fact for fact in document_evidence if fact.get("field") == "work_hours"]
        if work_hours:
            review_note = " 자동 판독 결과는 원본 대조가 필요합니다." if any(
                fact.get("needs_review") for fact in work_hours) else ""
            return {"status": "needs_review", "label": "근로시간 기재 확인·실제 시간 확인 필요",
                    "reason": "문서에서 근로시간 기재를 찾았습니다." + review_note +
                    " 기재된 시각 구간만으로 실제 근로시간 합계를 알 수 없습니다. 근로일별 출퇴근·휴게시간과 대상 기간을 확인해야 합니다."}
        if any(fact.get("field") == "weekly_scheduled_hours" for fact in narrative_evidence):
            return {"status": "needs_review", "label": "설명한 근로시간 확인 필요",
                    "reason": "질문에서 주 소정근로시간 수치를 찾았습니다. 실제 근로일별 출퇴근·휴게시간과 대상 기간을 확인해야 합니다."}
        return {"status": "needs_review", "label": "근로시간 기재·실제 시간 확인 필요",
                "reason": "연결된 문서 근거에서 근로시간 기재를 찾지 못했습니다. 계약상 시간과 실제 근로일별 출퇴근·휴게시간을 확인해야 합니다."}
    if checks and all(check.get("status") == "present" for check in checks) and not any(
            evidence.get("needs_review") for evidence in document_evidence):
        return {"status": "no_issue_found", "label": "확인한 기재 항목에서 이상 없음",
                "reason": "판독한 기재 항목에서 빈칸을 찾지 못했습니다. 금액과 법 적용은 별도로 확인해야 합니다."}
    if narrative_evidence:
        return {"status": "needs_review", "label": "설명한 조건 확인 필요",
                "reason": "사용자 설명에서 관련 수치를 찾았습니다. 적용 조건과 원본을 확인해야 계산할 수 있습니다."}
    return {"status": "needs_review", "label": "사실관계 확인 필요",
            "reason": "관련 조문은 찾았지만 판단에 필요한 사실과 계산 조건이 충분하지 않습니다."}


def match_results(issues: list[dict[str, Any]], summaries: list[dict[str, Any]],
                  documents: list[dict[str, Any]], calculations: list[dict[str, Any]],
                  source_text: str, narrative_facts: list[dict[str, Any]] | None = None,
                  conflicts: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Use M2 issue IDs and verified citations; never infer a legal conclusion from a fact."""
    by_id = {item["topic_id"]: item for item in summaries if isinstance(item, dict) and isinstance(item.get("topic_id"), int)}
    result = []
    for issue in issues:
        issue_id = issue.get("issue_id")
        if not isinstance(issue_id, int):
            continue
        refs = _refs(issue)
        summary = by_id.get(issue_id, {})
        document_evidence = _facts(refs, documents)
        document_checks = _checks(refs, documents)
        related_calculations = _calculations(refs, calculations)
        narrative_evidence = _narrative(refs, narrative_facts or [])
        spans = _spans(issue, source_text)
        spans.extend({"start": fact["start"], "end": fact["end"], "text": fact["raw_text"]}
                     for fact in narrative_evidence if 0 <= fact["start"] < fact["end"] <= len(source_text)
                     and source_text[fact["start"]:fact["end"]] == fact["raw_text"])
        spans = [dict(start=start, end=end, text=text) for start, end, text in
                 dict.fromkeys((span["start"], span["end"], span["text"]) for span in spans)]
        assessment = _assessment(refs, document_checks, related_calculations, document_evidence,
                                 narrative_evidence, conflicts or [])
        result.append({"issue_id": issue_id, "title": summary.get("title") or issue.get("label", "확인 사항"),
                       "description": summary.get("description", ""), "severity": summary.get("severity", "warning"),
                       "law_refs": refs, "question_spans": spans,
                       "document_evidence": document_evidence, "document_checks": document_checks,
                       "narrative_evidence": narrative_evidence,
                       "calculations": related_calculations, "assessment": assessment})
    return result
