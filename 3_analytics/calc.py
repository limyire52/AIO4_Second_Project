"""M3 결정적 계산 Tool. 법적 적용 확인은 M1/M2의 책임이다."""
import argparse
import hashlib
import json
import re
import sys
from datetime import date
from decimal import Decimal as D, InvalidOperation, ROUND_HALF_UP, localcontext
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from pydantic import BaseModel, ConfigDict, Field, ValidationError

SUPPORTED_CALC_TYPES = {"overtime", "minwage", "annual", "injury"}


class Request(BaseModel):
    model_config = ConfigDict(strict=True)
    calc_type: str
    inputs: dict


class Response(BaseModel):
    status: Literal["success", "empty", "missing_input", "error"]
    data: dict = Field(default_factory=dict)
    sources: list[dict] = Field(default_factory=list)
    missing_inputs: list[str] = Field(default_factory=list)
    error: str | None = None


def _number(value, name, positive=False):
    text = str(value)
    if isinstance(value, bool) or not isinstance(value, (str, int, float, D)) or len(text) > 30:
        raise ValueError(f"{name}: 숫자 입력이 필요합니다.")
    if not re.fullmatch(r"(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d+)?", text):
        raise ValueError(f"{name}: 유한한 0 이상의 숫자가 필요합니다.")
    number = D(text.replace(",", ""))
    if positive and number == 0:
        raise ValueError(f"{name}: 0보다 커야 합니다.")
    return number


def _date(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise ValueError("날짜는 YYYY-MM-DD 형식이어야 합니다.")
    return date.fromisoformat(value)


def _plan(kind, v):
    defaults = dict(overtime="overtime", minwage="comparison", annual="unused", injury="employer_compensation")
    mode = v.get("mode", defaults[kind])
    if not isinstance(mode, str):
        raise ValueError("mode는 문자열이어야 합니다.")
    flags, nums, article, law = ["applicability_confirmed"], {}, "", "근로기준법"
    if kind == "overtime" and mode in {"overtime", "night", "holiday", "weekly_holiday"}:
        flags += ["ordinary_wage_confirmed"]
        if v.get("ordinary_hourly_wage") is not None:
            nums["ordinary_hourly_wage"] = True
        else:
            nums.update(base_salary=True, ordinary_monthly_basis_hours=True)
            flags += ["base_salary_is_monthly_ordinary_wage"]
        if mode == "weekly_holiday":
            article = "제55조"
            flags += ["weekly_holiday_eligible", "weekly_holiday_not_already_included", "standard_40h_5day_basis_confirmed"]
            nums["weekly_scheduled_hours"] = True
            formula = "통상시급 × 주 소정근로시간 ÷ 40 × 8 (한 주, 40시간 이하 비례식)"
        else:
            article = "제56조"
            flags += ["article_56_applies"]
            if mode == "overtime":
                flags += ["daytime_overtime_only"]
                nums["overtime_hours"] = False
                formula = "통상시급 × 비휴일 주간 연장시간 × 1.5 (기본분 포함)"
            elif mode == "night":
                flags += ["night_hours_22_to_06_confirmed"]
                nums["night_hours"] = False
                formula = "통상시급 × 야간시간 × 0.5 (가산분만)"
            else:
                flags += ["holiday_daily_hours_confirmed"]
                formula = "통상시급 × Σ(일별 min(휴일시간,8)×1.5 + max(휴일시간-8,0)×2)"
    elif kind == "minwage" and mode == "comparison":
        law, article = "최저임금법", "제6조"
        flags += ["minimum_wage_rate_confirmed", "included_wage_scope_confirmed", "minimum_wage_hours_confirmed", "single_rate_period_confirmed"]
        nums = dict(included_wage=False, minimum_wage_basis_hours=True, minimum_hourly_wage=True, rate_year=True)
        formula = "기준시급 × 적용기준시간; 환산시급 = 최저임금 산입임금 ÷ 적용기준시간"
    elif kind == "annual" and mode == "unused":
        article = "제60조"
        flags += ["unused_leave_payable_confirmed", "daily_wage_basis_confirmed"]
        nums = dict(unused_days=False, daily_leave_wage=True)
        formula = "확인된 미사용 연차일수 × 확인된 1일 지급기준 임금"
    elif kind == "injury" and mode == "employer_compensation":
        article = "제79조"
        flags += ["article_79_applies", "average_wage_confirmed", "no_duplicate_compensation_confirmed", "compensation_days_confirmed"]
        nums = dict(average_daily_wage=True, compensation_days=False, paid_daily_wage=False)
        formula = "(1일 평균임금 − 동일 대상일 기지급 일급) × 0.6 × 대상 일수"
    else:
        raise ValueError("지원하지 않는 계산 mode입니다.")
    return mode, flags, nums, law, article, formula


def _facts(v):
    document = v.get("document_result", {})
    if not isinstance(document, dict):
        raise ValueError("document_result는 M3 응답 또는 data 객체여야 합니다.")
    if "status" in document:
        if document["status"] != "success":
            raise ValueError("성공한 문서 결과만 계산 후보로 사용할 수 있습니다.")
        document = document.get("data", {})
    if not isinstance(document, dict):
        raise ValueError("document_result.data 형식 오류입니다.")
    facts = document.get("facts", [])
    confirmed = v.get("confirmed_fact_fields", [])
    locations = document.get("source_locations", [])
    if not isinstance(locations,list):
        raise ValueError("document_result.source_locations는 목록이어야 합니다.")
    if not isinstance(facts, list) or any(not isinstance(f, dict) for f in facts) or not isinstance(confirmed, list) or any(not isinstance(f,str) for f in confirmed):
        raise ValueError("facts와 confirmed_fact_fields는 목록이어야 합니다.")
    evidence, pending = [], []
    for field, target, unit in [("hourly_wage", "ordinary_hourly_wage", "원/시간"), ("monthly_salary", "base_salary", "원/월")]:
        candidates = [f for f in facts if f.get("field") == field]
        if not candidates or target in v:
            continue
        if field not in confirmed or any(f.get("unit") != unit for f in candidates):
            pending.append(target)
            continue
        amounts = {_number(f.get("value"), field, True) for f in candidates}
        if len(amounts) != 1:
            pending.append(target)
            continue
        v[target] = next(iter(amounts))
        for fact in candidates:
            item = {k:fact.get(k) for k in ("field", "page", "extraction_method", "needs_review")}
            item.update(source_format=document.get("source_format","pdf"), location_basis=document.get("location_basis","pdf_page"))
            location = next((loc for loc in locations if isinstance(loc,dict) and loc.get("page")==fact.get("page")),None)
            if location:
                item["source_location"] = {k:location[k] for k in ("page","kind","part","paragraph","table","row","physical_page") if k in location}
            evidence.append(item)
    return evidence, pending


def _law(v, law, article, missing):
    reference = _date(v["reference_date"]) if v.get("reference_date") is not None else None
    if reference is None:
        missing.append("reference_date")
    result = v.get("law_result")
    if result is None:
        missing.append("law_result")
        return []
    if not isinstance(result, dict) or result.get("status") != "success" or not isinstance(result.get("data"), dict):
        raise ValueError("law_result는 성공한 M2 응답이어야 합니다.")
    if reference and result["data"].get("reference_date") != reference.isoformat():
        missing.append("law_result.data.reference_date: 기준일과 동일하게 재조회")
    sources = result.get("sources", [])
    if not isinstance(sources, list) or any(not isinstance(s, dict) for s in sources):
        raise ValueError("law_result.sources 형식 오류입니다.")
    matched = []
    for s in sources:
        if s.get("law") != law or re.sub(r"\s", "", str(s.get("article"))) != article:
            continue
        url = urlparse(str(s.get("url", "")))
        if s.get("verified") != "verified" or url.scheme != "https" or url.hostname not in {"law.go.kr", "www.law.go.kr"}:
            continue
        if not s.get("effective_date") or (reference and _date(s["effective_date"]) > reference):
            continue
        matched.append(s)
    if not matched:
        missing.append(f"law_result.sources: verified {law} {article}")
    return matched


def _evaluate(kind, mode, n, v):
    if kind == "overtime":
        hourly = n.get("ordinary_hourly_wage")
        if hourly is None:
            hourly = n["base_salary"] / n["ordinary_monthly_basis_hours"]
        if mode == "overtime":
            amount = hourly * n["overtime_hours"] * D("1.5")
        elif mode == "night":
            amount = hourly * n["night_hours"] * D("0.5")
        elif mode == "weekly_holiday":
            if n["weekly_scheduled_hours"] > 40:
                raise ValueError("현재 주휴 비례식은 확인된 주 40시간 이하 조건만 지원합니다.")
            amount = hourly * n["weekly_scheduled_hours"] / 40 * 8
        else:
            amount = hourly * sum((min(h,D(8))*D("1.5") + max(h-8,D(0))*2 for h in v["holiday_daily_hours"]), D(0))
        return amount, {"ordinary_hourly_wage": str(hourly)}
    if kind == "minwage":
        if n["rate_year"] != D(v["reference_date"][:4]):
            raise ValueError("최저임금 rate_year와 기준일 연도가 다릅니다.")
        amount = n["minimum_hourly_wage"] * n["minimum_wage_basis_hours"]
        return amount, {"converted_hourly_wage": str(n["included_wage"]/n["minimum_wage_basis_hours"]),
                        "arithmetic_shortfall": str(max(D(0),amount-n["included_wage"]))}
    if kind == "annual":
        return n["unused_days"] * n["daily_leave_wage"], {}
    if n["compensation_days"] != n["compensation_days"].to_integral_value() or n["paid_daily_wage"] > n["average_daily_wage"]:
        raise ValueError("재해보상 일수는 정수이며 기지급 일급은 평균일급 이하여야 합니다.")
    return (n["average_daily_wage"]-n["paid_daily_wage"]) * D("0.6") * n["compensation_days"], {}


def _minimum_wage_reference(v, missing):
    """최신 고시의 금액도 대상일에 맞게 선택한다. 법적 적용 판단은 하지 않는다."""
    if v.get("reference_date") is None:
        return None
    target = _date(v["reference_date"])
    folder = Path(__file__).with_name("reference")
    try:
        meta = json.loads((folder / "minimum_wage_rates.json").read_text(encoding="utf-8"))
        if hashlib.sha256((folder / "minimum_wage_decisions.html").read_bytes()).hexdigest() != meta["sha256"]:
            raise ValueError("최저임금 공식 출처 해시가 일치하지 않습니다.")
        records = [r for r in meta["records"] if _date(r["effective_from"]) <= target <= _date(r["effective_to"])]
    except (OSError, KeyError, TypeError):
        raise ValueError("최저임금 기준 자료를 읽지 못했습니다. reference 파일을 확인하세요.") from None
    if len(records) != 1:
        missing.append("minimum_wage_reference: 대상 연도의 공식 시급 자료 갱신 필요")
        return None
    record = records[0]
    factor = _number(v.get("minimum_wage_reduction_factor",1), "minimum_wage_reduction_factor", True)
    if factor not in (D(1),D("0.9")):
        raise ValueError("최저임금 감액계수는 1 또는 확인된 수습 감액 0.9만 지원합니다.")
    if factor != 1 and v.get("minimum_wage_reduction_confirmed") is not True:
        missing.append("minimum_wage_reduction_confirmed")
    applicable = D(record["hourly_wage"]) * factor
    if v.get("minimum_hourly_wage") is None:
        v["minimum_hourly_wage"] = str(applicable)
    elif _number(v["minimum_hourly_wage"],"minimum_hourly_wage",True) != applicable:
        raise ValueError("입력 최저시급이 대상일의 공식 기준액·확인된 감액계수와 다릅니다.")
    if v.get("rate_year") is None:
        v["rate_year"] = record["year"]
    return dict(**record, url=meta["url"], checked_on=meta["checked_on"],
                reduction_factor=str(factor), applicable_hourly_wage=str(applicable), reference_kind="wage_rate")


def _calculate(kind, v):
    evidence, pending = _facts(v)
    mode, flags, required, law, article, formula = _plan(kind, v)
    missing, numbers = [], {}
    wage_reference = _minimum_wage_reference(v, missing) if kind == "minwage" else None
    sources = _law(v, law, article, missing)
    missing += [flag for flag in flags if v.get(flag) is not True]
    for name, positive in required.items():
        if v.get(name) is None:
            missing.append(name)
        else:
            numbers[name] = _number(v[name], name, positive)
    if kind == "overtime" and mode == "holiday":
        hours = v.get("holiday_daily_hours")
        if hours is None:
            missing.append("holiday_daily_hours")
        elif not isinstance(hours, list) or not hours:
            raise ValueError("holiday_daily_hours는 날짜별 순근로시간 숫자 목록이어야 합니다.")
        else:
            v["holiday_daily_hours"] = [_number(h,"holiday_daily_hours") for h in hours]
            if any(h > 24 for h in v["holiday_daily_hours"]):
                raise ValueError("하루 휴일근로시간은 24시간 이하여야 합니다.")
    data = dict(calc_type=kind, mode=mode, formula=formula, law=f"{law} {article}",
                rows=[[k,str(x)] for k,x in numbers.items()], document_evidence=evidence,
                legal_judgment_performed=False, assumptions=["M1/M2가 법령 적용·입력값을 확인한 조건부 계산",
                "최종 합계를 원 단위 ROUND_HALF_UP, 중간값 반올림 없음"])
    details = {"overtime":"주간 비휴일 연장근로의 대가와 가산분 포함",
               "night":"22~06시 야간 가산분만 계산. 기본분·연장·휴일 가산은 별도",
               "holiday":"날짜별 휴일 근로대가와 가산분 포함. 유급휴일 자체 임금·야간가산 별도",
               "weekly_holiday":"한 주 기준 주 40시간·5일 통상근로자 대비 비례식. 이미 월급에 포함된 금액 중복 제외",
               "comparison":"최저임금 감액·산입범위·동일 시급 적용기간 확인 후 비교",
               "unused":"연차 발생·소멸·사용촉진·지급 임금 기준은 M1/M2에서 확인",
               "employer_compensation":"같은 일별 기지급액이 적용되는 기간. 산재보험 휴업급여 70% 계산이 아님"}
    data["assumptions"].append(details[mode])
    if wage_reference is not None:
        data["minimum_wage_reference"] = wage_reference
    no_apply = [f for f in ("article_56_applies", "article_79_applies", "weekly_holiday_eligible")
                if f in flags and v.get(f) is False]
    if no_apply:
        data.update(reason="전달받은 적용 조건이 해당하지 않아 이 산식으로 계산하지 않습니다.", unsupported_conditions=no_apply)
        return Response(status="empty", data=data, sources=sources).model_dump()
    missing += [f"confirmed_fact_fields / 단위 / 상충값 확인: {name}" for name in pending if name in required]
    if v.get("actual_paid") is not None:
        actual = _number(v["actual_paid"],"actual_paid")
        if v.get("actual_paid_same_scope_confirmed") is not True:
            missing.append("actual_paid_same_scope_confirmed")
    if missing:
        labels = {"reference_date":"계산 대상 시점(YYYY-MM-DD)", "law_result":"팀원 M2의 실제 법령 매칭 응답",
                  "applicability_confirmed":"해당 사용자에게 법령이 적용되는지 확인", "ordinary_wage_confirmed":"통상임금에 해당하는 임금인지 확인",
                  "base_salary":"확인된 월 통상임금", "ordinary_monthly_basis_hours":"월 통상임금 산정 기준시간(209로 자동 가정하지 않음)",
                  "ordinary_hourly_wage":"확인된 통상시급", "overtime_hours":"휴게시간을 뺀 주간·비휴일 연장근로시간",
                  "night_hours":"22시~다음날 06시 사이의 순근로시간", "holiday_daily_hours":"휴일 날짜별 순근로시간 목록",
                  "unused_days":"지급 대상이 되는 미사용 연차일수", "daily_leave_wage":"연차 1일의 지급기준 임금",
                  "unused_leave_payable_confirmed":"사용촉진·소멸 등을 검토한 뒤 연차수당 지급 대상인지 확인",
                  "daily_wage_basis_confirmed":"연차수당의 1일 임금 산정 기준을 확인",
                  "actual_paid_same_scope_confirmed":"기지급액과 계산액의 대상 기간·수당 범위가 같은지 확인",
                  "minimum_hourly_wage":"대상 연도·조건에 적용되는 최저시급", "minimum_wage_basis_hours":"대상 기간 최저임금 적용기준시간",
                  "included_wage":"최저임금 산입범위를 확인한 임금액", "average_daily_wage":"확인된 1일 평균임금",
                  "paid_daily_wage":"재해보상 대상일에 이미 지급된 일급(없으면 0)", "compensation_days":"재해 휴업보상 대상 일수"}
        data["questions"] = [{"field": f, "message": labels.get(f, f"{f} 조건의 확인 또는 입력이 필요합니다.")} for f in dict.fromkeys(missing)]
        return Response(status="missing_input", data=data, sources=sources, missing_inputs=list(dict.fromkeys(missing))).model_dump()
    amount, extra = _evaluate(kind, mode, numbers, v)
    rounded = int(amount.quantize(D(1),rounding=ROUND_HALF_UP))
    data.update(extra, expected_amount=rounded, exact_amount=str(amount), unit="원", reference_date=v["reference_date"], badge=f"계산 금액 {rounded:,}원")
    if v.get("actual_paid") is not None:
        data.update(actual_amount=str(actual), difference=str(amount-actual), shortfall_amount=str(max(D(0),amount-actual)))
    data["warnings"] = ["산술 비교 결과이며 위법·체불 확정 또는 법률 자문이 아닙니다."]
    return Response(status="success", data=data, sources=sources).model_dump()


def calculate_labor(calc_type: str, inputs: dict[str, Any]) -> dict[str, Any]:
    """공통 시그니처와 4개 CalcType·응답 5개 키 유지. M1/M2 import 없음."""
    try:
        request = Request(calc_type=calc_type, inputs=inputs)
        if request.calc_type not in SUPPORTED_CALC_TYPES:
            raise ValueError("지원하지 않는 계산 유형입니다.")
        with localcontext() as context:
            context.prec = 80
            return _calculate(request.calc_type, dict(request.inputs))
    except ValidationError:
        return Response(status="error", error="calc_type은 문자열, inputs는 객체여야 합니다.").model_dump()
    except (ValueError, InvalidOperation) as exc:
        return Response(status="error", error=str(exc)).model_dump()


def main():
    parser = argparse.ArgumentParser(description="확인된 문서 사실·법령 결과로 계산")
    parser.add_argument("calc_type", choices=sorted(SUPPORTED_CALC_TYPES))
    parser.add_argument("--inputs", required=True, help="UTF-8 입력 JSON 파일")
    args = parser.parse_args()
    try:
        result = calculate_labor(args.calc_type, json.loads(Path(args.inputs).read_text(encoding="utf-8-sig")))
    except (OSError, ValueError):
        result = Response(status="error", error="입력 JSON 파일을 읽을 수 없습니다.").model_dump()
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return int(result["status"] == "error")


if __name__ == "__main__":
    raise SystemExit(main())
