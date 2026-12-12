"""Bounded comparison of a saved roster calculation with one uploaded document."""
from __future__ import annotations

import re
from importlib import import_module
from typing import Any


def _amount(value: Any) -> int | None:
    match = re.search(r"\d[\d,]*", str(value or ""))
    return int(match.group().replace(",", "")) if match else None


def compare(payroll: dict[str, Any], document: dict[str, Any]) -> dict[str, Any]:
    kind = (document.get("data") or {}).get("kind")
    data = document.get("data") or {}
    if kind == "contract":
        from .contract_payslip_comparison import _contract_start, _contract_wage
        rate = next((_amount(fact.get("value")) for fact in data.get("facts") or []
                     if fact.get("field") in {"base_hourly_wage", "hourly_wage"}
                     and _amount(fact.get("value")) is not None), None)
        roster_rate = _amount(payroll.get("hourly_wage"))
        wage, wage_label = _contract_wage(data)
        start = _contract_start(data)
        dates = [str(row.get("date") or "")[:7] for row in payroll.get("records") or []]
        months = {date for date in dates if re.fullmatch(r"20\d{2}-\d{2}", date)}
        if start and months and max(months) < start:
            headline = "계약서와 근무표에 임금 정보가 있지만 적용 기간이 다릅니다."
            detail = f"계약서 근로개시 {start}, 근무표 기간 {', '.join(sorted(months))}입니다. 같은 적용 기간의 계약서인지 확인해 주세요."
        elif rate is None and wage is not None:
            headline = "계약서의 임금 금액은 찾았지만 근무표 시급과 직접 비교할 수 없습니다."
            detail = (f"계약서 {wage_label} {wage:,}원, 근무표 계산 시급 "
                      f"{f'{roster_rate:,}원' if roster_rate is not None else '미확인'}입니다. "
                      "계약서의 월급·일급·시급 선택 여부를 확인해 주세요.")
        elif rate is None or roster_rate is None:
            headline = "근무표 계산에 쓴 시급과 계약서의 시급을 대조할 수 없습니다."
            detail = "계약서의 시급 또는 근무표 계산에 적용한 시급을 확인하지 못했습니다. 계약서 원본의 임금 항목을 확인해 주세요."
        elif rate == roster_rate:
            headline = "근무표 계산에 쓴 시급과 계약서의 시급이 일치합니다."
            detail = f"두 자료의 시급은 각각 {rate:,}원입니다. 실제 근무시간과 약정 소정근로시간은 별도로 비교해야 합니다."
        else:
            headline = "근무표 계산에 쓴 시급과 계약서의 시급이 다릅니다."
            detail = f"계약서 {rate:,}원, 근무표 계산 {roster_rate:,}원입니다. 계약 변경이나 적용 기간을 확인해야 합니다."
    elif kind == "payslip":
        from .contract_payslip_comparison import payslip_period
        parsed = import_module("3_analytics.payslip_v2.extractor").extract_payslip(document)
        period = payslip_period(parsed, data)
        dates = [str(row.get("date") or "")[:7] for row in payroll.get("records") or []]
        months = {date for date in dates if re.fullmatch(r"20\d{2}-\d{2}", date)}
        if not months or not period or months != {period[:7]}:
            headline = "근무표와 급여명세서의 대상 기간을 맞춰야 합니다."
            detail = f"근무표 기간 {', '.join(sorted(months)) or '미확인'}, 명세서 귀속연월 {period or '미확인'}입니다. 같은 기간의 자료로 다시 확인해 주세요."
        else:
            items = {item.get("항목"): item.get("금액") for item in parsed.get("지급") or []}
            pairs = [("연장", "overtime", "연장근로수당"), ("야간", "night", "야간근로수당"),
                     ("휴일", "holiday", "휴일근로수당")]
            shown = [(label, _amount((payroll.get("components") or {}).get(key)), items.get(item))
                     for label, key, item in pairs if key in (payroll.get("components") or {}) and item in items]
            if not shown:
                headline = "근무표와 급여명세서에서 직접 대응되는 수당 항목을 찾지 못했습니다."
                detail = "명세서에 연장·야간·휴일 수당이 구분되어 있는지 확인해 주세요."
            else:
                headline = "같은 귀속월의 근무표 계산액과 급여명세서 수당을 나란히 확인했습니다."
                detail = " ".join(f"{label}: 근무표 가산분 {expected:,}원, 명세서 {actual:,}원."
                                  for label, expected, actual in shown if expected is not None and actual is not None)
                detail += " 근무표 값은 가산분이고 명세서 수당은 기본 임금을 포함할 수 있어, 이 차이만으로 미지급액을 확정할 수 없습니다."
    else:
        raise ValueError("계약서 또는 급여명세서만 대조할 수 있습니다.")
    return {"status": "partial", "headline": headline, "answer": f"{headline} {detail}",
            "summary": [detail], "missing_inputs": [],
            "choices": [{"label": "계산식 보기", "value": "계산식 보기", "action": "followup"}]}
