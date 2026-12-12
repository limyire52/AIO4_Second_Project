"""Opt-in whole-contract review using the existing M3 extraction result."""
from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from typing import Any

CONFIG = Path(__file__).resolve().parents[2] / "config" / "minimum_wage.json"
CHECKS = {
    "wage_amount": "임금", "wage_components": "임금 구성", "wage_calculation": "임금 계산방법",
    "payment_method": "임금 지급방법", "work_hours": "소정근로시간", "holidays": "휴일",
    "annual_leave": "연차", "workplace": "근무장소", "job_description": "업무",
    "break_time": "휴게시간", "document_delivery": "교부",
}


def enabled() -> bool:
    return str(__import__("os").getenv("CONTRACT_REVIEW_ENABLED", "true")).lower() not in {"0", "false", "no", "off"}


def is_request(question: str, documents: dict[str, Any], focus: dict[str, Any]) -> bool:
    if not enabled() or not documents:
        return False
    contracts = [doc for doc in documents.values() if doc.data.get("kind") == "contract"]
    if not contracts:
        return False
    broad_request = re.search(r"전체|전반|항목|모든|법적(?:으로)?\s*문제|위법|문제되는", question)
    generic_request = (len(documents) == 1 and len(contracts) == 1 and
                       re.search(r"(?:이거|이것|이 문서|첨부(?:한)? 문서)\s*(?:보고|보구)?\s*(?:확인|검토|봐줘|봐 줘)", question))
    if not (broad_request or generic_request):
        return False
    # Without an explicit document type, only an unambiguous single attachment
    # can supply the referent of a generic request.
    if "계약서" not in question and not (len(documents) == 1 and len(contracts) == 1 and
            (generic_request or re.search(r"(?:이거|이것|이 문서|첨부(?:한)? 문서).{0,12}(?:보고|항목)|(?:보고|항목).{0,12}(?:확인|검토)", question))):
        return False
    # Every specific topic keeps the existing one-issue route.
    return focus.get("skill") in (None, "contract")


def _money(value: Any) -> int | None:
    match = re.search(r"\d[\d,]*", str(value or ""))
    return int(match.group().replace(",", "")) if match else None


def evaluate(documents: dict[str, Any], reference_date: str = "") -> dict[str, Any]:
    file_id, document = next((key, value) for key, value in documents.items()
                             if value.data.get("kind") == "contract")
    data = document.data
    facts = data.get("facts") or []
    items = {item.get("field"): item for item in (data.get("contract_review") or {}).get("items", [])}
    pages = data.get("masked_pages") or []
    text = "\n".join(pages)
    issues, ok, details = [], [], {"calculations": [], "laws": [], "evidence": []}

    def add(level: str, item: str, reason: str, field: str | None = None):
        source = items.get(field or item) or {}
        refs = [f"{file_id}:{entry.get('page', 1)}:{field or item}" for entry in source.get("evidence", [])]
        issues.append({"level": level, "item": item, "reason": reason, "evidence_refs": refs})
        details["evidence"].extend({"ref": ref, "text": entry.get("raw_text", "")}
                                   for ref, entry in zip(refs, source.get("evidence", [])))

    for field, label in CHECKS.items():
        source = items.get(field)
        if source is None:
            # M3 completeness checklist versions may omit this field; inspect text conservatively.
            if field in {"wage_components", "wage_calculation", "employer_name", "worker_name"}:
                continue
            add("확인 필요", label, "해당 항목의 기재를 확인하지 못했습니다.", field)
        elif source.get("status") == "present" or (field == "document_delivery" and
                source.get("status") == "needs_review" and re.search(r"교부함|교부한다|교부하였|교부 완료", text)):
            ok.append(label)
        elif source.get("status") in {"blank", "missing"}:
            add("보완 필요", label, "기재가 없거나 비어 있습니다.", field)
        else:
            add("확인 필요", label, "기재 내용이나 판독 결과를 원문과 대조해야 합니다.", field)

    start = next((fact.get("value", "") for fact in facts if fact.get("field") == "contract_period"), "")
    year_match = re.search(r"20\d{2}", str(start)) or re.search(r"20\d{2}", text)
    year = year_match.group() if year_match else (reference_date[:4] if reference_date else "")
    wages = json.loads(CONFIG.read_text(encoding="utf-8"))["records"]
    threshold = wages.get(year, {}).get("monthly_209_hours")
    salary = next((_money(fact.get("value")) for fact in facts
                   if fact.get("field") in {"monthly_salary", "base_salary"} and _money(fact.get("value")) is not None), None)
    monthly_allowances = []
    for fact in facts:
        raw = str(fact.get("raw_text") or "")
        if re.search(r"매월|월\s*정기", raw) and re.search(r"수당", raw) and not re.search(r"피복비|활동비|실비|교통비", raw):
            amount = _money(fact.get("value"))
            if amount is not None:
                monthly_allowances.append(amount)
    if not monthly_allowances:
        monthly_allowances = [int(value.replace(",", "")) for value in re.findall(
            r"(?:매월|월\s*정기)[^\n]{0,30}?(?:수당)[^\n\d]{0,8}?(\d[\d,]*)\s*원", text)
            if not re.search(r"피복비|활동비|실비", text[max(0, text.find(value)-20):text.find(value)+20])]
    if salary is not None and threshold is not None:
        combined = salary + sum(monthly_allowances)
        details["calculations"].append(f"{year}년 월 환산 기준 {threshold:,}원; 기본 임금 {salary:,}원, 정기 수당 합산 {combined:,}원")
        if salary < threshold and combined < threshold:
            add("위반 소지", "임금", f"월 {salary:,}원, 정기 수당 합산 {combined:,}원으로 {year}년 월 기준 {threshold:,}원보다 낮습니다.", "wage_amount")
        elif salary < threshold:
            add("확인 필요", "임금", "정기 수당의 최저임금 산입 여부를 확인해야 합니다.", "wage_amount")
    elif salary is None:
        add("확인 필요", "임금", "월 임금 또는 시급을 확정하지 못해 최저임금 비교가 필요합니다.", "wage_amount")
    else:
        add("확인 필요", "최저임금", "근로개시일 연도의 기준 금액을 확인해야 합니다.")
    if re.search(r"(?:토.{0,8}일|토요일.{0,8}일요일).{0,15}주휴일|주휴일.{0,15}(?:토.{0,8}일|토요일.{0,8}일요일)", text):
        add("보완 필요", "휴일", "토요일과 일요일을 모두 주휴일로 적어 유급 주휴일과 무급휴무일을 구분해야 합니다.", "holidays")
    if re.search(r"(?:대표자|사용자)\s*(?:성명|이름)?\s*[:：]\s*(?:주식회사|㈜|\(주\))", text):
        add("보완 필요", "서명란", "대표자 성명 대신 회사명이 적혀 있습니다.", "employer_name")
    if re.search(r"상여금", text) and not re.search(r"상여금.{0,30}(?:매월|매년|분기|지급일|지급조건)", text):
        add("확인 필요", "상여금", "지급 주기와 조건을 확인해야 합니다.", "bonus")
    if re.search(r"피복비|활동비|실비", text):
        add("확인 필요", "실비성 수당", "실비변상 성격인지 확인한 뒤 최저임금 산입 여부를 판단해야 합니다.")
    if re.search(r"근로개시|근로계약기간|계약기간", text):
        ok.append("근로개시일")
    if re.search(r"사회보험|4대보험", text):
        ok.append("사회보험")
    disputed = {item["item"] for item in issues}
    ok = [item for item in dict.fromkeys(ok) if item not in disputed]
    verdict = (f"계약서에서 위반 소지 {sum(x['level']=='위반 소지' for x in issues)}건, "
               f"보완 필요 {sum(x['level']=='보완 필요' for x in issues)}건을 찾았습니다.")
    follow_up = "임금 지급 내역이나 서명된 원본을 대조해 볼까요?" if issues else "계약서 원본과 교부 여부를 함께 확인할까요?"
    return {"verdict": verdict, "issues": issues, "ok_items": ok,
            "follow_up": follow_up, "details": details}
