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
                  ("wage_components", "payment_period", "pay_period"), ("급여명세서", "월급명세서", "급여내역서")),
)


def _normalise(value: str) -> str:
    value = unicodedata.normalize("NFKC", value or "").casefold()
    return re.sub(r"[\s·・_\-]", "", value)


def map_law_issue(issue: dict[str, Any]) -> list[str]:
    text = _normalise(" ".join(str(issue.get(key, "")) for key in ("label", "description", "title")))
    return [term.concept_id for term in TERMS
            if any(_normalise(word) in text for word in term.legal_terms + term.aliases)]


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
