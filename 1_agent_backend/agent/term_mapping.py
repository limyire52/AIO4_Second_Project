"""M1 표준 용어 매핑: M2 법령 표현과 M3 현장 필드를 연결한다."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class CanonicalTerm:
    concept_id: str
    legal_terms: tuple[str, ...]
    document_fields: tuple[str, ...]
    aliases: tuple[str, ...]


TERMS = (
    CanonicalTerm("overtime_work", ("연장근로", "시간외근로"),
                  ("overtime_pay",), ("야근", "잔업", "초과근무", "연장근무", "오버타임")),
    CanonicalTerm("night_work", ("야간근로",),
                  ("night_pay",), ("밤근무", "심야근무", "야간수당")),
    CanonicalTerm("holiday_work", ("휴일근로",),
                  ("holiday_pay",), ("특근", "공휴일근무", "휴일근무")),
    CanonicalTerm("base_salary", ("기본급",),
                  ("base_salary",), ("본봉",)),
    CanonicalTerm("monthly_salary", ("월급", "월급여"),
                  ("monthly_salary",), ("월보수",)),
    CanonicalTerm("hourly_wage", ("시급", "시간당 임금"),
                  ("hourly_wage",), ("시간급",)),
    CanonicalTerm("ordinary_wage", ("통상임금",),
                  ("hourly_ordinary_wage", "daily_ordinary_wage"), ("통상시급",)),
    CanonicalTerm("average_wage", ("평균임금",),
                  ("daily_avg_wage",), ("산재1일평균임금",)),
    CanonicalTerm("bonus", ("상여금",),
                  ("bonus",), ("보너스", "정기상여금", "명절상여금", "특별상여금")),
    CanonicalTerm("break_time", ("휴게시간",),
                  ("break_time", "break_minutes"), ("새참", "쉬는시간", "점심시간", "중식시간", "식사시간")),
    CanonicalTerm("work_hours", ("근로시간", "소정근로시간"),
                  ("work_hours",), ("근무시간", "출퇴근시간")),
    CanonicalTerm("wage_statement", ("임금명세서",),
                  ("wage_components", "payment_period", "pay_period", "payment_date", "gross_pay", "deductions", "total_deduction", "net_pay"), ("급여명세서", "월급명세서", "급여내역서")),
    # M3___.md의 기본 facts·상세 날짜를 제17조 기재 점검 후보로 연결한다.
    # 연결은 기재 후보일 뿐, 적법성이나 지급 의무를 확정하지 않는다.
    CanonicalTerm("contract_terms", ("근로조건 명시", "근로계약"),
                  ("monthly_salary", "base_salary", "hourly_wage", "work_hours", "contract_period",
                   "payday", "payment_method", "holidays", "annual_leave"), ("계약서",)),
)

# M2의 확인된 조문과 M3 필드 사이의 연결은 이 개념표 하나에서 관리한다.
# 제56조의 임금 필드는 계산 입력 후보이며 가산수당 지급 여부를 단정하지 않는다.
ARTICLE_CONCEPTS = {
    ("근로기준법", "제17조"): ("contract_terms",),
    ("근로기준법", "제48조"): ("wage_statement", "base_salary", "overtime_work", "night_work", "holiday_work"),
    ("근로기준법", "제50조"): ("work_hours",),
    ("근로기준법", "제56조"): ("overtime_work", "night_work", "holiday_work", "base_salary", "monthly_salary", "hourly_wage"),
    ("근로기준법", "제55조"): ("work_hours", "hourly_wage"),
    ("근로기준법", "제60조"): ("work_hours", "monthly_salary"),
    ("최저임금법", "제6조"): ("base_salary", "monthly_salary", "hourly_wage"),
}


def _normalise(value: str) -> str:
    value = unicodedata.normalize("NFKC", value or "").casefold()
    return re.sub(r"[\s·・_\-]", "", value)


def map_law_issue(issue: dict[str, Any]) -> list[str]:
    text = _normalise(" ".join(str(issue.get(key, "")) for key in ("label", "description", "title")))
    concepts = {term.concept_id for term in TERMS
                if any(_normalise(word) in text for word in term.legal_terms + term.aliases)}
    for ref in issue.get("law_refs", []):
        if isinstance(ref, dict) and ref.get("verified") == "verified":
            article = str(ref.get("article", "")).split()[0]
            concepts.update(ARTICLE_CONCEPTS.get((ref.get("law"), article), ()))
    return sorted(concepts)


def fields_for_law_refs(refs: list[dict[str, Any]], document_kind: str | None = None) -> set[str]:
    """검증된 조문에 연결된 M3 필드만 문서 근거 후보로 허용한다."""
    # 호출자는 matched_results._refs에서 공식 URL·verified를 먼저 검증한다.
    concepts = {concept for ref in refs
                for concept in ARTICLE_CONCEPTS.get((ref.get("law"), str(ref.get("article", "")).split()[0]), ())}
    if document_kind != "contract":
        concepts.discard("contract_terms")
    return {field for term in TERMS if term.concept_id in concepts for field in term.document_fields}


def map_document_facts(facts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    mapped = []
    for fact in facts:
        field = str(fact.get("field", ""))
        concepts = [term.concept_id for term in TERMS if field in term.document_fields]
        mapped.append({**fact, "concept_ids": concepts})
    return mapped


def map_statement_details(details: dict[str, Any]) -> list[dict[str, Any]]:
    """M3 상세 항목 후보를 연결하되 원문 이름과 확인 필요 표시를 보존한다."""
    mapped = []
    # M3___.md의 STATEMENT_LABELS·DATE_LABELS는 이미 표준 field로 추출된다.
    # 날짜·금액을 새로운 법적 결론으로 바꾸지 않고 출처 위치와 검토 표시를 유지한다.
    for group in ("critical_amounts", "dates"):
        values = details.get(group) or {}
        if not isinstance(values, dict):
            continue
        for field, entries in values.items():
            for entry in entries if isinstance(entries, list) else []:
                if not isinstance(entry, dict):
                    continue
                concepts = [term.concept_id for term in TERMS if field in term.document_fields]
                mapped.append({"group": group, "field": field, "value": entry.get("value"),
                               "page": entry.get("page"), "raw_text": entry.get("raw_text"),
                               "concept_ids": concepts, "needs_review": entry.get("needs_review", False)})
    for group in ("line_items",):
        for item in details.get(group, []) or []:
            if not isinstance(item, dict):
                continue
            label = str(item.get("canonical_name") or item.get("name") or "")
            concepts = [term.concept_id for term in TERMS
                        if any(_normalise(word) == _normalise(label)
                               for word in term.legal_terms + term.aliases)]
            mapped.append({"group": group, "name": item.get("name"),
                           "canonical_name": item.get("canonical_name"),
                           "concept_ids": concepts,
                           "needs_review": item.get("needs_review", False),
                           "alias_requires_confirmation": item.get("alias_requires_confirmation", False)})
    return mapped
