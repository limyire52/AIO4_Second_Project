"""Deterministic, independent checks for the opt-in payslip review."""
from __future__ import annotations

import json
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from typing import Any

RATES = Path(__file__).resolve().parents[2] / "config" / "payslip_rates.json"


def _row(kind: str, item: str, shown: str, standard: str, judgment: str,
         law: str, difference: int | None = None) -> dict[str, Any]:
    return {"구분": kind, "항목": item, "명세서값": shown, "기준값": standard,
            "판단": judgment, "근거법령": law, "차액": difference}


def _setting(data: dict) -> tuple[dict, dict]:
    config = json.loads(RATES.read_text(encoding="utf-8"))
    period = data.get("기본정보", {}).get("귀속연월") or ""
    if period[:4] not in config["years"]:
        raise ValueError("귀속연월의 기준 요율을 확인할 수 없습니다")
    return config, config["years"][period[:4]]


def _item(data: dict, name: str) -> int | None:
    return next((entry["금액"] for entry in data.get("지급", []) if name in entry["항목"]), None)


def check_ordinary_wage(data: dict) -> list[dict]:
    config, _ = _setting(data)
    base = _item(data, "기본급")
    formula_rates = [item["통상시급"] for item in data.get("산출식", []) if item.get("통상시급")]
    if base is None or not formula_rates:
        return [_row("확인필요", "통상시급", "미확인", "기본급÷월 소정근로시간", "산출식 시급을 확인해 주세요.", "근로기준법 제56조")]
    listed = min(formula_rates)
    baseline = Decimal(base) / config["monthly_hours"]
    expected = int(baseline.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    result = [_row("위반" if Decimal(listed) < baseline else "적정", "통상시급",
                   f"{listed:,}원", f"{expected:,}원", "기본급 기준보다 낮습니다." if listed < baseline else "기본급 기준을 충족합니다.",
                   "근로기준법 제56조", max(0, expected-listed))]
    meal = _item(data, "식대")
    if meal:
        with_meal = int((Decimal(base+meal)/config["monthly_hours"]).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        result.append(_row("확인필요", "고정수당의 통상임금 산입", f"식대 {meal:,}원", f"포함 시 {with_meal:,}원/시간",
                           "전 직원에게 정기·일률 지급되는지 확인해 주세요.", "근로기준법 제2조·제56조"))
    return result


def check_premiums(data: dict, workplace_size: str | None = None) -> list[dict]:
    config, _ = _setting(data)
    base = _item(data, "기본급")
    if base is None:
        return []
    ordinary = Decimal(base) / config["monthly_hours"]
    rows = []
    for formula in data.get("산출식", []):
        amount = _item(data, formula["항목"])
        multiplier = formula.get("배율")
        hours = formula.get("근로시간")
        if hours is None:
            hours = formula.get("역산근로시간")
        if amount is None or multiplier is None or hours is None:
            continue
        expected = int((ordinary*Decimal(str(multiplier))*Decimal(str(hours))).quantize(Decimal("1"), rounding=ROUND_HALF_UP))
        difference = max(0, expected-amount)
        small = workplace_size == "5인 미만"
        rows.append(_row("확인필요" if small else "위반" if difference else "적정", formula["항목"],
                         f"{amount:,}원", f"{expected:,}원", "5인 미만 사업장 여부에 따라 가산 적용을 확인해야 합니다." if small else
                         "5인 이상 사업장 기준으로 재계산했습니다." if workplace_size is None else "기재된 시간으로 재계산했습니다.",
                         "근로기준법 제56조", difference if not small else None))
        if formula["항목"] == "휴일근로수당" and multiplier < 2:
            rows.append(_row("확인필요", "휴일 8시간 초과", "배율 미확인", "8시간 초과분 2.0배",
                             "8시간 초과분이 있었는지 확인해 주세요.", "근로기준법 제56조"))
        if formula["항목"] in {"연장근로수당", "야간근로수당"} and multiplier < 2:
            rows.append(_row("확인필요", "연장·야간 중복", "배율 미확인", "중복 시간 2.0배",
                             "같은 시간에 연장·야간근로가 겹쳤는지 확인해 주세요.", "근로기준법 제56조"))
    return rows


def check_required_fields(data: dict) -> list[dict]:
    rows = []
    info = data.get("기본정보") or {}
    if not info.get("성명") or not info.get("사번"):
        rows.append(_row("확인필요", "근로자 식별", "일부 미확인", "성명·생년월일 또는 사번",
                         "마스킹 전 원본의 기재를 확인해 주세요.", "근로기준법 제48조 제2항"))
    if not info.get("지급일"):
        rows.append(_row("위반", "지급일", "미기재", "지급일 기재", "지급일을 확인하지 못했습니다.", "근로기준법 시행령 제27조의2"))
    for label, present in (("임금총액", data.get("지급액계") is not None),
                           ("항목별 지급액", bool(data.get("지급"))),
                           ("공제 항목별 금액", bool(data.get("공제"))),
                           ("공제액 총액", data.get("공제액계") is not None),
                           ("항목별 계산방법", bool(data.get("산출식")))):
        if not present:
            rows.append(_row("위반", label, "미기재", "명세서에 기재", "필수 기재사항을 확인하지 못했습니다.",
                             "근로기준법 제48조 제2항·시행령 제27조의2"))
    for formula in data.get("산출식", []):
        if formula.get("근로시간") is None:
            rows.append(_row("위반", formula["항목"]+" 실제 근로시간", "변수만 기재", "실제 시간 수 기재",
                             "금액에서 역산한 시간은 명세서 기재를 대신하지 못합니다.", "근로기준법 시행령 제27조의2"))
    return rows


def check_minimum_wage(data: dict) -> list[dict]:
    config, rate = _setting(data)
    base = _item(data, "기본급")
    if base is None:
        return [_row("확인필요", "최저임금", "기본급 미확인", "시급 기준", "산입 임금을 확인해 주세요.", "최저임금법 제6조")]
    hourly = Decimal(base)/config["monthly_hours"]
    minimum = rate["minimum_hourly"]
    shortage = max(0, int((Decimal(minimum)-hourly)*config["monthly_hours"]))
    return [_row("위반" if hourly < minimum else "적정", "최저임금", f"{int(hourly):,}원/시간",
                 f"{minimum:,}원/시간", "기본급 기준으로 비교했습니다.", "최저임금법 제6조", shortage)]


def check_insurance(data: dict) -> list[dict]:
    _, rate = _setting(data)
    gross = data.get("지급액계")
    if gross is None:
        return []
    taxable = gross - sum(row["금액"] for row in data.get("지급", []) if row.get("비과세"))
    expected_health = int(Decimal(taxable)*Decimal(str(rate["health"]))//10)*10
    mappings = {"국민연금": Decimal(taxable)*Decimal(str(rate["pension"])),
                "건강보험": Decimal(expected_health),
                "장기요양": Decimal(expected_health)*Decimal(str(rate["long_term_care_of_health"])),
                "고용보험": Decimal(taxable)*Decimal(str(rate["employment"]))}
    rows = []
    for name, value in mappings.items():
        listed = next((item["금액"] for item in data.get("공제", []) if name in item["항목"]), None)
        if listed is None:
            continue
        expected = int(value//10)*10
        different = expected > 0 and abs(listed-expected)/expected >= .1
        rows.append(_row("확인필요" if different else "적정", name, f"{listed:,}원", f"약 {expected:,}원",
                         "신고 기준소득월액·보수월액을 확인해 주세요." if different else "단순 요율 대조 범위입니다.",
                         "국민연금법·국민건강보험법·고용보험법", None))
    return rows


def check_totals(data: dict) -> list[dict]:
    failed = data.get("불일치합계") or []
    return [_row("확인필요" if failed else "적정", "합계 계산", ", ".join(failed) if failed else "세 합계 일치",
                 "항목 합계 및 실지급액", "원문 수치를 다시 확인해 주세요." if failed else "산술이 일치합니다.",
                 "근로기준법 제48조 제2항")]


def check_meal(data: dict) -> list[dict]:
    config, _ = _setting(data)
    meal = next((item for item in data.get("지급", []) if "식대" in item["항목"]), None)
    if meal is None:
        return []
    valid = meal.get("비과세") and meal["금액"] <= config["meal_tax_free_limit"]
    return [_row("적정" if valid else "확인필요", "식대 비과세", f"{meal['금액']:,}원",
                 f"월 {config['meal_tax_free_limit']:,}원", "한도 내 기재입니다." if valid else "비과세 조건을 확인해 주세요.",
                 "소득세법 제12조")]


def run_checks(data: dict, workplace_size: str | None = None) -> list[dict]:
    rows = []
    for check in (check_ordinary_wage, check_required_fields, check_minimum_wage,
                  check_insurance, check_totals, check_meal):
        rows.extend(check(data))
    rows.extend(check_premiums(data, workplace_size))
    if workplace_size == "5인 미만":
        for row in rows:
            if row["항목"] == "통상시급" and row["구분"] == "위반":
                row["구분"] = "확인필요"
                row["판단"] = "5인 미만 사업장에서는 가산수당 적용 여부를 별도로 확인해야 합니다."
                row["차액"] = None
    order = {"위반": 0, "확인필요": 1, "적정": 2}
    return sorted(rows, key=lambda row: order[row["구분"]])


def premium_shortage_with_meal(data: dict) -> int | None:
    config, _ = _setting(data)
    base, meal = _item(data, "기본급"), _item(data, "식대")
    if base is None or meal is None:
        return None
    ordinary = Decimal(base+meal)/config["monthly_hours"]
    shortage = 0
    for formula in data.get("산출식", []):
        amount = _item(data, formula["항목"])
        hours = formula.get("근로시간") if formula.get("근로시간") is not None else formula.get("역산근로시간")
        if amount is not None and hours is not None and formula.get("배율") is not None:
            expected = int((ordinary*Decimal(str(formula["배율"]))*Decimal(str(hours))).quantize(
                Decimal("1"), rounding=ROUND_HALF_UP))
            shortage += max(0, expected-amount)
    return shortage
