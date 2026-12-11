"""Build bounded M2 queries from issue/slot codes and validated legal terms.

No user fact values or document passages are sent to M2 through this builder.
"""
from __future__ import annotations

import re
from importlib import import_module
from typing import Any
import yaml

from .consultation import SLOTS
from .document_context import legal_search_terms, whole_document_terms
from .question_skills import BY_NAME
from .term_mapping import TERMS
from .state import CaseState

ISSUE_TERMS = {
    "dismissal_notice": "해고예고",
    "unfair_dismissal": "부당해고",
    "wage_arrears": "임금체불",
    "annual_leave": "연차 유급휴가",
    "overtime_pay": "연장근로수당",
    "contract_terms": "근로조건 명시",
}
DOCUMENT_KIND_TERMS = {"payslip": "급여명세서", "contract": "근로계약서"}
SLOT_TERMS = {
    "regular_employee_count": "상시 근로자 수",
    "dismissal_reason": "해고 사유",
    "written_notice": "해고 서면 통지",
    "dismissal_date": "해고 통보일",
    "tenure_months": "근속 기간",
    "unpaid_period": "임금 미지급 기간",
    "agreed_wage": "약정 임금",
    "work_schedule": "근무 일정",
    "overtime_hours": "연장근로 시간",
    "contract_document": "근로계약서",
}
ARTICLE = re.compile(r"제\s*\d{1,4}\s*조(?:의\s*\d{1,3})?(?:\s*제\s*\d{1,2}\s*항)?")


def _explicit_refs(masked_question: str) -> list[str]:
    terms = import_module("2_data_search.labor_terms")
    laws = sorted(terms.LABOR_LAWS, key=len, reverse=True)
    found = []
    occupied: list[tuple[int, int]] = []
    for law in laws:
        for match in re.finditer(re.escape(law), masked_question):
            if any(start < match.end() and match.start() < end for start, end in occupied):
                continue
            occupied.append(match.span())
            nearby = masked_question[match.end():match.end() + 25]
            article = ARTICLE.search(nearby)
            if article:
                found.append(f"{law} {re.sub(r'\s+', '', article.group())}")
    if not found and not any(law in masked_question for law in laws):
        found = [re.sub(r"\s+", "", match.group()) for match in ARTICLE.finditer(masked_question)]
    return list(dict.fromkeys(found))[:3]


def build_law_query(*, case: CaseState, current_issues: list[str], focus: dict[str, Any],
                    masked_question: str, masked_note: str = "", document_context: list[dict[str, Any]],
                    documents: dict[str, Any], skill_context: dict[str, Any],
                    retry_count: int = 0) -> str:
    """Use controlled labels; issue_slots ranks questions but never states legal thresholds."""
    issues = current_issues or case.active_issues
    parts: list[str] = [ISSUE_TERMS[code] for code in issues if code in ISSUE_TERMS]
    skill = BY_NAME.get(focus.get("skill"))
    if skill:
        parts.append(skill.label)
        parts.extend(alias for alias in skill.aliases if alias in masked_question)
    local_terms = import_module("2_data_search.labor_terms")
    parts.extend(topic.legal for topic in local_terms.matched_topics(masked_question + " " + masked_note)[:4])
    parts.extend(_explicit_refs(masked_question))
    table = yaml.safe_load(SLOTS.read_text(encoding="utf-8"))
    for issue in issues:
        for row in table.get(issue, []):
            slot = row["slot"]
            if slot in SLOT_TERMS:
                parts.append(SLOT_TERMS[slot])
    if focus.get("wants_amount"):
        parts.append("계산 요청")
    if focus.get("full_review") or not skill:
        document_terms = (whole_document_terms(documents) if focus.get("full_review")
                          else legal_search_terms(document_context))
        parts.extend(document_terms)
    for document in documents.values():
        document = getattr(document, "data", document)
        if isinstance(document, dict):
            kind_term = DOCUMENT_KIND_TERMS.get(document.get("kind"))
            if kind_term:
                parts.append(kind_term)
    for match in skill_context.get("matches") or []:
        approved_terms = {topic.legal for topic in local_terms.TOPICS}
        approved_terms.update(term for item in TERMS for term in item.legal_terms)
        for term in match.get("search_terms") or []:
            if isinstance(term, str) and term in approved_terms:
                parts.append(term)
    if retry_count:
        parts.append("관련 법령 적용 조건 재확인")
    cleaned = list(dict.fromkeys(part for part in parts if part))
    return " ".join(cleaned)[:400] if cleaned else "근로기준법 일반 문의"


def allowed_categories(categories: list[str] | None) -> list[str]:
    legal = import_module("2_data_search.labor_terms")
    allowed = {topic.category for topic in legal.TOPICS}
    return [category for category in (categories or []) if category in allowed][:5]
