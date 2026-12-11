"""Structured case understanding and deterministic fact/clarification policy.

The YAML table ranks questions only. Legal conclusions require existing M2 evidence.
"""
from __future__ import annotations

import re
from importlib import import_module
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, Field

from .state import CaseState, Fact, PendingQuestion

SLOTS = Path(__file__).resolve().parents[1] / "policy" / "issue_slots.yaml"
ISSUES = {
    "dismissal": ("unfair_dismissal", "dismissal_notice"),
    "annual_leave": ("annual_leave",),
    "overtime": ("overtime_pay",),
    "wage": ("wage_arrears",),
    "contract": ("contract_terms",),
}
CASE_WORDS = ("저는", "제가", "제 ", "우리", "근무했", "일했", "받았", "당했", "못 받", "안 줬", "사업장", "직원", "사장", "해고", "체불")
UNKNOWN = re.compile(r"모르겠|모름|기억\s*안|잘\s*몰라")
COUNT = re.compile(r"(?:상시\s*)?(?:근로자|직원|인원)\s*(\d{1,5})\s*명|(?<!\d)(\d{1,5})\s*명(?:\s*정도)?")
MONTHS = re.compile(r"(?<!\d)(\d{1,3})\s*개월")
HOURLY_WAGE = re.compile(r"(?:통상\s*)?시급(?:은|이|을|으로)?\s*[:：]?\s*(\d{1,3}(?:,\d{3})+|\d+)\s*원")
WORKPLACE_SIZE = re.compile(r"(?:5인\s*이상|5명\s*이상|5인\s*미만|5명\s*미만)")
DOCUMENT_FIELDS = {
    "regular_employee_count": ("employee_count", "regular_employee_count"),
    "tenure_months": ("tenure_months", "employment_months"),
    "agreed_wage": ("monthly_salary", "hourly_wage", "base_salary"),
    "overtime_hours": ("overtime_hours",),
    "work_schedule": ("work_hours", "weekly_scheduled_hours"),
    "dismissal_reason": ("dismissal_reason",),
    "written_notice": ("written_notice",),
    "dismissal_date": ("dismissal_date",),
    "unpaid_period": ("unpaid_period",),
}


def _safe_document_value(slot: str, value: str | int | float) -> str | None:
    """Store only narrow structured values; free text may contain unmasked names."""
    text = masked_text(str(value)).strip()
    if "[" in text or "]" in text:
        return None
    if slot == "contract_document":
        return "uploaded" if text == "uploaded" else None
    if slot in {"regular_employee_count", "tenure_months", "agreed_wage", "overtime_hours"}:
        normalized = re.sub(r"(?:원|명|개월|시간)$", "", text.replace(",", "").replace(" ", ""))
        return normalized if re.fullmatch(r"\d{1,12}(?:\.\d{1,2})?", normalized) else None
    if slot == "work_schedule":
        return text if re.fullmatch(r"\d{1,2}:\d{2}\s*[~∼〜–-]\s*\d{1,2}:\d{2}", text) else None
    if slot == "written_notice":
        return text if text in {"yes", "no", "있음", "없음", "받음", "미수령"} else None
    if slot in {"dismissal_date", "unpaid_period"}:
        return text if re.fullmatch(r"\d{4}[-./]\d{1,2}(?:[-./]\d{1,2})?", text) else None
    return None


class FactCandidate(BaseModel):
    slot: str
    value: str | int | float | None
    status: Literal["confirmed", "uncertain"]
    correction: bool = False
    unknown: bool = False


class Understanding(BaseModel):
    new_topic: bool = False
    user_role_candidate: Literal["worker", "employer", "unknown"] = "unknown"
    issue_candidates: list[str] = Field(default_factory=list)
    fact_updates: list[FactCandidate] = Field(default_factory=list)
    correction_detected: bool = False
    case_specific: bool = False


def masked_text(text: str) -> str:
    """Use M3's document masker before case understanding or summarization."""
    extractor = import_module("3_analytics.extract")
    return extractor._mask_pages([text or ""])[0]


def understand_case(masked: str, case: CaseState, focus: dict[str, Any]) -> Understanding:
    """Extract explicit user statements; no model-derived value is confirmed."""
    text = masked.strip()
    correction = bool(re.search(r"정정|아니고|아니라|사실은|실은|잘못\s*말", text))
    new_topic = bool(re.search(r"새\s*(?:상담|질문|사건)|다른\s*(?:사건|상담)|별개의\s*사건", text))
    role = "employer" if re.search(r"(?:사업주|사장|고용주|직원을\s*고용)", text) else "worker" if re.search(r"(?:근로자|알바|제가\s*일|저는\s*일)", text) else "unknown"
    skill = focus.get("skill")
    issues = list(ISSUES.get(skill, ()))
    if new_topic and focus.get("inherited_topic"):
        issues = []
    if skill == "wage" and not re.search(r"체불|못\s*받|미지급|안\s*줬", text):
        issues = []
    updates: list[FactCandidate] = []
    pending = case.pending_question
    if pending and UNKNOWN.search(text):
        updates.append(FactCandidate(slot=pending.slot, value=None, status="uncertain", unknown=True))
    elif pending:
        stripped = re.sub(r"^(?:아니요|아니|네|예)[,.\s]*", "", text)
        short = len(stripped) <= 30 and not any(word in stripped for word in ("왜", "어떻게", "질문", "상담"))
        if short:
            if pending.slot == "regular_employee_count":
                match = COUNT.search(stripped)
                if match:
                    value = int(next(group for group in match.groups() if group))
                    updates.append(FactCandidate(slot=pending.slot, value=value,
                                                 status="uncertain" if "정도" in stripped else "confirmed",
                                                 correction=correction or pending.slot in case.conflicts))
            elif pending.slot == "tenure_months":
                match = MONTHS.search(stripped)
                if match:
                    updates.append(FactCandidate(slot=pending.slot, value=int(match.group(1)),
                                                 status="uncertain" if "정도" in stripped else "confirmed",
                                                 correction=correction or pending.slot in case.conflicts))
            elif pending.slot == "hourly_wage":
                match = HOURLY_WAGE.search(stripped)
                if match:
                    updates.append(FactCandidate(slot=pending.slot, value=int(match.group(1).replace(",", "")),
                                                 status="confirmed", correction=correction or pending.slot in case.conflicts))
            elif pending.slot == "workplace_size":
                size = WORKPLACE_SIZE.search(stripped)
                count = COUNT.search(stripped)
                if size or count:
                    value = ("under_5" if "미만" in size.group() else "5_or_more") if size else (
                        "under_5" if int(next(group for group in count.groups() if group)) < 5 else "5_or_more")
                    updates.append(FactCandidate(slot=pending.slot, value=value, status="confirmed",
                                                 correction=correction or pending.slot in case.conflicts))
            elif pending.slot == "written_notice" and re.fullmatch(r"(?:네|예|받았어요|받았습니다|아니요|아니|못\s*받았어요)", text):
                updates.append(FactCandidate(slot=pending.slot, value="yes" if text in {"네", "예", "받았어요", "받았습니다"} else "no", status="confirmed"))
    count = COUNT.search(text)
    if count and not any(item.slot == "regular_employee_count" for item in updates):
        updates.append(FactCandidate(slot="regular_employee_count", value=int(next(group for group in count.groups() if group)),
                                     status="uncertain" if "정도" in text[count.start():count.end()+4] else "confirmed",
                                     correction=correction))
    months = MONTHS.search(text)
    if months and not any(item.slot == "tenure_months" for item in updates):
        updates.append(FactCandidate(slot="tenure_months", value=int(months.group(1)),
                                     status="uncertain" if "정도" in text[months.start():months.end()+4] else "confirmed",
                                     correction=correction))
    wage = HOURLY_WAGE.search(text)
    if wage and not any(item.slot == "hourly_wage" for item in updates):
        updates.append(FactCandidate(slot="hourly_wage", value=int(wage.group(1).replace(",", "")),
                                     status="confirmed", correction=correction))
    size = WORKPLACE_SIZE.search(text)
    if size and not any(item.slot == "workplace_size" for item in updates):
        updates.append(FactCandidate(slot="workplace_size", value="under_5" if "미만" in size.group() else "5_or_more",
                                     status="confirmed", correction=correction))
    concept_only = bool(re.search(r"(?:란|이란)\s*무엇|뜻(?:이|은)?|의미(?:가|는)?|개념|설명해", text)) and not updates and not pending
    return Understanding(new_topic=new_topic, user_role_candidate=role,
                         issue_candidates=issues, fact_updates=updates,
                         correction_detected=correction,
                         case_specific=not concept_only and bool(any(word in text for word in CASE_WORDS) or updates or pending))


def merge_facts(case: CaseState, understanding: Understanding) -> CaseState:
    """A correction invalidates affected evidence; conflicting values await confirmation."""
    if understanding.new_topic and case.turn:
        from .case_store import new_case
        previous_role = case.user_role
        case = new_case()
        case.user_role = previous_role
    case = case.model_copy(deep=True)
    if understanding.user_role_candidate != "unknown":
        case.user_role = understanding.user_role_candidate
    case.active_issues = list(dict.fromkeys([*case.active_issues, *understanding.issue_candidates]))
    for item in understanding.fact_updates:
        old = case.facts.get(item.slot)
        if item.unknown:
            case.facts[item.slot] = Fact(value=None, source="user", turn=case.turn + 1, status="uncertain")
            case.asked_slots[item.slot] = case.turn + 1
            case.pending_question = None
        elif old is not None and old.value != item.value and not item.correction:
            case.conflicts = list(dict.fromkeys([*case.conflicts, item.slot]))
            case.pending_question = PendingQuestion(slot=item.slot, text="앞서 알려주신 내용과 달라서 확인이 필요합니다. 어느 값이 맞나요?", asked_turn=case.turn + 1)
        else:
            case.facts[item.slot] = Fact(value=item.value,
                                         source="user_correction" if item.correction else "user",
                                         turn=case.turn + 1, status=item.status)
            case.conflicts = [slot for slot in case.conflicts if slot != item.slot]
            if item.correction:
                case.legal_evidence_ids = []
                case.resolved_issues = []
            if case.pending_question and case.pending_question.slot == item.slot:
                case.pending_question = None
    case.summary = "쟁점: " + ", ".join(case.active_issues[:8]) if case.active_issues else ""
    return case


def merge_document_facts(case: CaseState, documents: dict[str, Any], requested_ids: list[str]) -> CaseState:
    """Merge only masked M3 facts; keep user/document disagreements unresolved."""
    case = case.model_copy(deep=True)
    if not requested_ids:
        return case
    table = yaml.safe_load(SLOTS.read_text(encoding="utf-8"))
    slots = {row["slot"] for rows in table.values() for row in rows if row["document_extractable"]}
    failed = any(file_id not in documents for file_id in requested_ids)
    failed = failed or any((doc.status if hasattr(doc, "status") else doc.get("status")) == "error"
                           for doc in documents.values())
    unsafe_slots: set[str] = set()
    found: set[str] = set()
    for file_id, document in documents.items():
        data = document.data if hasattr(document, "data") else document.get("data", {})
        if not isinstance(data, dict) or data.get("masked") is not True:
            failed = True
            continue
        candidates: list[tuple[str, dict[str, Any]]] = []
        if data.get("kind") == "contract":
            candidates.append(("contract_document", {"value": "uploaded", "page": 1, "needs_review": False}))
        for item in data.get("facts") or []:
            if not isinstance(item, dict):
                continue
            for slot, fields in DOCUMENT_FIELDS.items():
                if item.get("field") in fields:
                    candidates.append((slot, item))
        for slot, item in candidates:
            value = item.get("value")
            page = item.get("page")
            if not isinstance(value, (str, int, float)) or not isinstance(page, int) or page < 1:
                continue
            safe_value = _safe_document_value(slot, value)
            if safe_value is None:
                unsafe_slots.add(slot)
                continue
            status = "confirmed" if item.get("needs_review") is False else "uncertain"
            basis = data.get("location_basis") or "page"
            evidence = f"{file_id}:{basis}:{page}"
            found.add(slot)
            existing = case.facts.get(slot)
            if existing is not None and str(existing.value) != safe_value:
                case.conflicts = list(dict.fromkeys([*case.conflicts, slot]))
                if slot not in case.asked_slots and case.pending_question is None:
                    case.pending_question = PendingQuestion(
                        slot=slot, text="사용자 설명과 문서 기재가 다릅니다. 실제 상황을 확인해 주세요.",
                        asked_turn=case.turn + 1)
                continue
            if existing is None:
                case.facts[slot] = Fact(value=safe_value, source="document", evidence_ref=evidence,
                                        turn=case.turn + 1, status=status)
    for slot in slots:
        if slot not in found and case.document_slot_status.get(slot) == "found" and slot in case.facts:
            continue
        case.document_slot_status[slot] = "found" if slot in found else "failed" if failed or slot in unsafe_slots else "absent"
    return case


def clarification_slots(case: CaseState, understanding: Understanding) -> list[tuple[str, str]]:
    if not understanding.case_specific or not case.active_issues:
        return []
    table = yaml.safe_load(SLOTS.read_text(encoding="utf-8"))
    candidates: dict[str, tuple[int, str]] = {}
    for issue in case.active_issues:
        for row in table.get(issue, []):
            slot = row["slot"]
            fact = case.facts.get(slot)
            if fact and (fact.status == "confirmed" or fact.value is None):
                continue
            if row["document_extractable"] and case.document_slot_status.get(slot) == "found":
                continue
            if slot in case.asked_slots or slot in case.conflicts:
                continue
            candidates.setdefault(slot, (int(row["impact"]), row["ask_template"]))
    return [(slot, text) for slot, (_, text) in sorted(candidates.items(), key=lambda item: -item[1][0])[:2]]
