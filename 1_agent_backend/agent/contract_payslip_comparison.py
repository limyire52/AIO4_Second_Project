"""Compare only amounts that can be identified in both uploaded documents."""
from __future__ import annotations

import re
from importlib import import_module
from typing import Any


def eligible(state: dict[str, Any]) -> bool:
    if "계약서와 급여명세서 대조" not in state.get("payload", {}).get("question", ""):
        return False
    kinds = {doc.data.get("kind") for doc in (state.get("documents") or {}).values()}
    return {"contract", "payslip"} <= kinds


def _amount(value: Any) -> int | None:
    match = re.search(r"\d[\d,]*", str(value or ""))
    return int(match.group().replace(",", "")) if match else None


def _contract_wage(data: dict[str, Any]) -> tuple[int | None, str]:
    for fact in data.get("facts") or []:
        if fact.get("field") in {"monthly_salary", "base_salary"}:
            amount = _amount(fact.get("value"))
            if amount is not None:
                return amount, "월 기본급"
    text = "\n".join(data.get("masked_pages") or [])
    match = re.search(r"월\s*\(\s*일\s*[,，]\s*시간\s*\)\s*급\s*[:：]?\s*(\d[\d,]*)\s*원", text)
    if match:
        return _amount(match.group(1)), "월(일, 시간)급(단위 선택 미확인)"
    return None, ""


def _contract_start(data: dict[str, Any]) -> str:
    text = "\n".join(data.get("masked_pages") or [])
    match = re.search(r"(?:근로계약기간|근로개시일)[^\n]{0,24}?(20\d{2})\s*년\s*(\d{1,2})\s*월", text)
    return f"{match.group(1)}-{int(match.group(2)):02d}" if match else ""


def payslip_period(parsed: dict[str, Any], data: dict[str, Any]) -> str:
    period = (parsed.get("기본정보") or {}).get("귀속연월") or ""
    if period:
        return str(period)[:7]
    text = "\n".join(data.get("masked_pages") or [])
    match = re.search(r"(20\d{2})\s*년\s*(\d{1,2})\s*월\s*(?:임금|급여)\s*명세서", text)
    return f"{match.group(1)}-{int(match.group(2)):02d}" if match else ""


def review(state: dict[str, Any]) -> dict[str, Any]:
    documents = state["documents"]
    contract = next(doc for doc in documents.values() if doc.data.get("kind") == "contract")
    payslip = next(doc for doc in documents.values() if doc.data.get("kind") == "payslip")
    facts = contract.data.get("facts") or []
    salary, wage_label = _contract_wage(contract.data)
    extractor = import_module("3_analytics.payslip_v2.extractor")
    parsed = extractor.extract_payslip(payslip.model_dump())
    base = next((item["금액"] for item in parsed.get("지급", []) if item.get("항목") == "기본급"), None)
    period = payslip_period(parsed, payslip.data)
    contract_period = next((str(fact.get("value") or "") for fact in facts
                            if fact.get("field") == "contract_period"), "")
    contract_start = _contract_start(contract.data)
    if salary is None or base is None:
        headline = "계약서와 급여명세서의 기본급을 대조할 수 없습니다."
        detail = "계약서의 월 기본급 또는 급여명세서의 기본급을 확인하지 못했습니다. 두 문서의 해당 항목을 원본에서 확인해 주세요."
        status = "partial"
    elif period and ((contract_start and period[:7] < contract_start) or
                     (contract_period and period[:4] not in contract_period)):
        headline = "두 문서에 임금 금액은 있지만 적용 기간이 달라 직접 대조할 수 없습니다."
        detail = (f"계약서 {wage_label} {salary:,}원, 급여명세서 기본급 {base:,}원입니다. "
                  f"계약서 근로개시 {contract_start or contract_period}, 명세서 귀속연월 {period}입니다. "
                  "같은 근로자·적용 기간의 자료인지 확인해 주세요.")
        status = "partial"
    elif wage_label != "월 기본급":
        headline = "두 문서의 임금 금액을 찾았지만 임금 단위를 확인해야 합니다."
        detail = (f"계약서 {wage_label} {salary:,}원, 급여명세서 월 기본급 {base:,}원입니다. "
                  "계약서에서 월급·일급·시급 중 어떤 항목에 표시했는지 확인해야 금액을 직접 비교할 수 있습니다.")
        status = "partial"
    elif salary == base:
        headline = "계약서의 월 기본급과 급여명세서의 기본급이 일치합니다."
        detail = f"두 문서에 각각 {salary:,}원으로 기재되어 있습니다. 실제 지급 여부는 입금 내역으로 별도 확인해야 합니다."
        status = "completed"
    else:
        headline = "계약서의 월 기본급과 급여명세서의 기본급이 다릅니다."
        detail = f"계약서 {salary:,}원, 급여명세서 {base:,}원으로 차이는 {base-salary:+,}원입니다. 근무 기간·시간·계약 변경 여부를 확인해야 지급 부족 여부를 판단할 수 있습니다."
        status = "partial"
    response = dict(state["response"])
    response.update(status=status, headline=headline, answer=f"{headline} {detail}",
                    summary=[detail], missing_inputs=[], matched_issues=[])
    return response
