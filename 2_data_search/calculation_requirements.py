"""M2가 찾은 계약서 검토 항목과 M3 계산 입력의 연결 규격."""
from __future__ import annotations

import re
from decimal import Decimal
from math import isfinite
from urllib.parse import urlsplit

from .law_api import api_date
from .labor_terms import INJURY, INJURY_DECREE, LABOR, LABOR_DECREE, MINIMUM_WAGE, MINIMUM_WAGE_DECREE, RETIREMENT, compact

STANDARD_CONTRACT_URL = "https://www.moel.go.kr/policy/policydata/view.do?bbs_seq=20250300356"
MINIMUM_WAGE_TABLE = "https://www.minimumwage.go.kr/minWage/policy/decisionMain.do"

# 각 필드는 계약서, 급여명세서 또는 별도로 확인한 근태·인사 자료에 대응한다.
_REQUIREMENTS = {
    "minwage": {
        "label": "최저임금 비교",
        "law_targets": ((MINIMUM_WAGE, "제6조"), (MINIMUM_WAGE, "제5조"), (MINIMUM_WAGE, "제5조의2"),
                        (MINIMUM_WAGE_DECREE, "제5조")),
        "contract_fields": ("임금 단위와 금액", "임금 구성 항목", "소정근로시간", "유급휴일"),
        "required_inputs": ("work_period", "countable_wage", "minimum_wage_basis_hours",
                            "applicable_minimum_hourly_wage"),
        "evidence": ("대상 기간 급여명세서", "적용 시점의 최저임금 고시", "임금 산입·적용 예외 확인"),
        "reference_urls": (MINIMUM_WAGE_TABLE,),
    },
    "overtime": {
        "label": "연장·야간·휴일근로 수당",
        "law_targets": ((LABOR, "제56조"), (LABOR, "제11조"), (LABOR, "제50조"), (LABOR, "제53조")),
        "contract_fields": ("소정근로시간", "휴게시간", "근무일과 휴일", "임금 구성 항목"),
        "required_inputs": ("work_period", "ordinary_hourly_wage", "employee_count",
                            "overtime_hours", "night_hours", "holiday_hours"),
        "evidence": ("실제 출퇴근·휴게 기록", "시간대·휴일 구분 및 중복 시간 확인",
                     "해당 기간 급여명세서", "단시간근로 여부와 적용 예외 확인"),
    },
    "annual": {
        "label": "미사용 연차수당",
        "law_targets": ((LABOR, "제60조"), (LABOR, "제61조"), (LABOR, "제11조"), (LABOR, "제18조")),
        "contract_fields": ("근로 시작일", "계약기간", "소정근로시간", "연차 유급휴가 조항"),
        "required_inputs": ("leave_reference_date", "unused_payable_leave_days", "leave_daily_pay",
                            "leave_pay_basis"),
        "evidence": ("출근율과 연차 발생·사용 내역", "사용촉진 절차·소멸·지급 의무 확인",
                     "취업규칙의 통상임금 또는 평균임금 적용 기준"),
    },
    "weekly_holiday": {
        "label": "주휴수당",
        "law_targets": ((LABOR, "제55조"), (LABOR_DECREE, "제30조"), (LABOR, "제18조")),
        "contract_fields": ("주별 소정근로시간과 근로일", "유급휴일", "임금 단위와 금액"),
        "required_inputs": ("target_week", "scheduled_weekly_hours", "scheduled_workdays",
                            "attended_workdays", "employment_dates", "paid_weekly_holiday_hours",
                            "applicable_hourly_wage", "weekly_holiday_pay_already_included"),
        "evidence": ("대상 주 근태와 근로관계 유지 여부", "4주 평균 소정근로시간 또는 짧은 근로기간 확인",
                     "월급 등에 포함된 주휴일 임금 확인"),
    },
    "dismissal_notice": {
        "label": "해고예고수당",
        "law_targets": ((LABOR, "제26조"),),
        "contract_fields": ("입사일", "임금 구성 항목"),
        "required_inputs": ("employment_start_date", "dismissal_date", "notice_given", "ordinary_daily_wage",
                            "notice_exception_applies"),
        "conditional_inputs": ("notice_date",),
        "evidence": ("실제 해고일과 예고 여부·일자", "계속근로 3개월 미만 등 제26조 예외 확인"),
    },
    "shutdown_allowance": {
        "label": "휴업수당",
        "law_targets": ((LABOR, "제46조"), (LABOR_DECREE, "제26조"), (LABOR, "제2조")),
        "contract_fields": ("소정근로일·근로시간", "임금 구성 항목"),
        "required_inputs": ("shutdown_period", "employer_responsibility", "affected_work_schedule",
                            "average_daily_wage", "ordinary_daily_wage", "wages_paid_during_shutdown",
                            "labor_commission_approval"),
        "evidence": ("휴업 통지와 휴업 사유", "휴업일별 소정근로시간과 지급 내역", "노동위원회 승인 및 적용 범위"),
    },
    "wage_delay_interest": {
        "label": "미지급 임금 지연이자",
        "law_targets": ((LABOR, "제37조"), (LABOR_DECREE, "제17조"), (LABOR_DECREE, "제18조"),
                        (LABOR, "제36조"), (LABOR, "제43조")),
        "contract_fields": ("임금 지급일", "임금 단위와 구성"),
        "required_inputs": ("employment_status", "payment_due_date", "arrears_amount", "payment_history",
                            "interest_end_date", "applicable_annual_interest_rate", "excluded_delay_periods"),
        "evidence": ("재직·퇴직 여부와 지급기일", "부분 지급일 및 지급액", "제37조 시행일·부칙 적용례",
                     "시행령의 제외 기간과 적용 이율"),
    },
    "average_wage": {
        "label": "평균임금",
        "law_targets": ((LABOR, "제2조"), (LABOR_DECREE, "제2조")),
        "contract_fields": ("근로 시작일", "임금 구성 항목"),
        "required_inputs": ("calculation_event_date", "employment_start_date", "wage_history",
                            "excluded_periods_and_wages", "ordinary_daily_wage"),
        "evidence": ("산정 사유 발생일 전 3개월의 임금과 기간", "법령상 제외할 기간과 해당 임금",
                     "평균임금과 통상임금 비교"),
    },
    "severance": {
        "label": "퇴직금",
        "law_targets": ((RETIREMENT, "제8조"), (RETIREMENT, "제4조"), (LABOR, "제2조"), (RETIREMENT, "제9조")),
        "contract_fields": ("입사일과 계약기간", "소정근로시간", "임금·퇴직급여 관련 조항"),
        "required_inputs": ("employment_start_date", "retirement_date", "scheduled_weekly_hours",
                            "qualifying_service_period", "average_daily_wage", "retirement_benefit_scheme"),
        "evidence": ("계속근로기간과 주당 근로시간 변동", "퇴직금 제도 적용 여부", "평균임금 산정과 지급 내역"),
    },
    "injury": {
        "label": "산재 휴업급여",
        "law_targets": ((INJURY, "제52조"), (INJURY, "제37조"), (INJURY, "제53조"), (INJURY, "제54조"),
                        (INJURY_DECREE, "제27조")),
        "contract_fields": ("근로 시작일", "임금 구성 항목"),
        "required_inputs": ("occupational_injury_status", "qualifying_nonwork_period", "average_daily_wage",
                            "partial_work_pay", "benefit_exceptions"),
        "evidence": ("공단 결정·요양 자료", "취업하지 못한 기간", "부분 취업·저소득 등 특례 확인"),
    },
    "injury_disability": {
        "label": "산재 장해급여",
        "law_targets": ((INJURY, "제57조"), (INJURY_DECREE, "제53조")),
        "contract_fields": ("근로 시작일", "임금 구성 항목"),
        "required_inputs": ("disability_grade", "average_daily_wage", "payment_type", "benefit_exceptions"),
        "evidence": ("공단의 장해등급 결정", "장해급여 산정 기준일과 평균임금",
                     "별표 2의 지급일수와 제57조의 지급 형태·예외"),
    },
    "injury_survivor": {
        "label": "산재 유족급여",
        "law_targets": ((INJURY, "제62조"), (INJURY, "제63조")),
        "contract_fields": ("임금 구성 항목",),
        "required_inputs": ("occupational_death_status", "average_daily_wage", "survivors_eligibility",
                            "qualifying_person_count", "payment_type"),
        "evidence": ("업무상 사망 인정 자료", "유족 관계와 사망 당시 생계 공동 여부",
                     "별표 3 기준과 연금·일시금 지급 요건"),
    },
    "employer_injury_compensation": {
        "label": "회사 지급 재해보상·재해부조",
        "law_targets": ((LABOR, "제79조"), (LABOR, "제78조"), (LABOR, "제93조"), (INJURY, "제80조")),
        "contract_fields": ("임금 구성 항목", "사업장 적용 취업규칙"),
        "required_inputs": ("payment_category", "employer_payment_details", "injury_insurance_benefits",
                            "applicable_policy_date"),
        "evidence": ("회사 지급 명목과 지급 내역", "사업장 재해부조 규정 또는 합의서",
                     "공단 지급결정과 동일 사유 보상 여부 확인"),
    },
    "travel_expense": {
        "label": "출장비 사내규정 정산",
        "law_targets": (),
        "contract_fields": ("해당 사업장의 출장여비규정 또는 단체협약"),
        "required_inputs": ("trip_dates", "trip_destination", "company_travel_policy",
                            "approved_expenses", "receipts", "advances_or_corporate_card_payments"),
        "evidence": ("출장일에 유효한 회사 규정", "교통비·숙박비·식비·일비의 정액·실비와 상한",
                     "승인, 증빙과 선지급 내역"),
    },
}

_STANDARD_CONTRACT_TYPES = ("minwage", "overtime", "annual", "weekly_holiday")
_SOURCE_CALC_TYPES = {
    "unpaid-overtime": "overtime",
    "employer-shutdown": "shutdown_allowance",
    "annual-leave-units": "annual",
    "annual-leave-promotion": "annual",
    "probation-minimum-wage": "minwage",
    "weekly-holiday": "weekly_holiday",
    "delay-interest-transition": "wage_delay_interest",
    "employer-injury-payment": "employer_injury_compensation",
    "injury-leave": "injury",
    "injury-leave-claim-form": "injury",
    "injury-disability-annex": "injury_disability",
    "injury-survivor-annex": "injury_survivor",
    "business-trip-accident": "injury",
    "business-trip-expense": "travel_expense",
}

_KEYWORDS = {
    "minwage": ("최저임금", "최저시급", "시급미달", "시급이적", "시급이너무"),
    "overtime": ("연장수당", "연장근로", "연장근무", "야근", "잔업", "초과근무", "초과수당",
                 "시간외수당", "야간수당", "야간근로", "휴일수당", "휴일근로", "휴일근무", "특근"),
    "annual": ("연차", "월차", "유급휴가", "미사용휴가", "휴가못쓰"),
    "weekly_holiday": ("주휴", "일주일개근"),
    "dismissal_notice": ("해고예고", "갑자기잘렸", "갑자기짤렸", "오늘부로나오지말",
                         "오늘부터나오지", "내일부터나오지", "한달전에안알려"),
    "shutdown_allowance": ("휴업수당", "회사사정으로쉬", "회사사정으로일을못", "사용자귀책휴업"),
    "wage_delay_interest": ("지연이자", "체불이자", "밀린월급이자", "미지급임금이자"),
    "average_wage": ("평균임금",),
    "severance": ("퇴직금",),
    "injury": ("휴업급여", "산재수당", "산재로쉬", "일하다다쳤", "일하다가다쳤", "작업중다쳤",
               "출장중다쳤", "출장중사고", "출장길사고", "출장가다가다쳤", "출장가다가사고"),
    "injury_disability": ("장해급여", "장해보상연금", "장해보상일시금", "산재장해", "산재장애등급"),
    "injury_survivor": ("유족급여", "유족보상연금", "유족보상일시금", "산재사망보상", "업무중사망"),
    "employer_injury_compensation": ("공상처리", "공상합의", "공상으로", "공상비", "회사가지급한치료비",
                                   "회사가치료비", "재해부조", "휴업보상"),
    "travel_expense": ("출장비", "출장여비", "출장정산", "출장교통비", "출장숙박비", "출장식비"),
}
_PRIMARY_ARTICLES = {
    "minwage": {(MINIMUM_WAGE, "제5조"), (MINIMUM_WAGE, "제5조의2"), (MINIMUM_WAGE, "제6조"),
                (MINIMUM_WAGE_DECREE, "제5조")},
    "overtime": {(LABOR, "제56조")},
    "annual": {(LABOR, "제60조"), (LABOR, "제61조")},
    "weekly_holiday": {(LABOR, "제55조"), (LABOR_DECREE, "제30조")},
    "dismissal_notice": {(LABOR, "제26조")},
    "shutdown_allowance": {(LABOR, "제46조"), (LABOR_DECREE, "제26조")},
    "wage_delay_interest": {(LABOR, "제37조"), (LABOR_DECREE, "제17조"), (LABOR_DECREE, "제18조")},
    "average_wage": {(LABOR_DECREE, "제2조")},
    "severance": {(RETIREMENT, "제4조"), (RETIREMENT, "제8조"), (RETIREMENT, "제9조")},
    "injury": {(INJURY, "제52조"), (INJURY, "제53조"), (INJURY, "제54조"), (INJURY_DECREE, "제27조")},
    "injury_disability": {(INJURY, "제57조"), (INJURY_DECREE, "제53조")},
    "injury_survivor": {(INJURY, "제62조"), (INJURY, "제63조")},
    "employer_injury_compensation": {(LABOR, "제78조"), (LABOR, "제79조"), (INJURY, "제80조")},
    "travel_expense": set(),
}


def plan_calculations(issue, reference_date, explicit_articles=(), workplace_matches=(), *, document_clauses=()):
    """계산 대상, 확인할 입력과 근거 조회 대상을 JSON 응답용으로 반환한다."""
    normalized = compact(issue)
    # 보관·보존을 묻는 질문은 계약 내용 검토가 아니므로 표준계약서 항목을 붙이지 않는다.
    retention = any(term in normalized for term in ("보관", "보존"))
    # 계약기간 자체를 정하는 문구는 계약 내용 검토가 아니라 기간제 사용기간 문제다.
    fixed_term_period = "계약기간" in normalized
    explicit = set(explicit_articles)
    employment_issue = any(match["source_id"].startswith("employment-")
                           and (match["expressions"] or match["matched_terms"]) for match in workplace_matches)
    contract_requested = (document_clauses or (LABOR, "제17조") in explicit
                          or any(term in normalized for term in (
                              "표준계약서", "표준근로계약서", "계약서검토", "계약서조항", "계약서사본", "계약서교부")))
    contract_review = (not retention and not fixed_term_period
                       and (not employment_issue or contract_requested)
                       and any(term in normalized for term in ("표준계약서", "계약서", "근로계약", "고용계약")))
    grounded = {_SOURCE_CALC_TYPES.get(match["source_id"])
                for match in workplace_matches if match["expressions"]}
    selected = [
        kind for kind, words in _KEYWORDS.items()
        if kind in grounded or any(word in normalized for word in words) or explicit & _PRIMARY_ARTICLES[kind]
    ]
    if contract_review and not selected:
        selected = _STANDARD_CONTRACT_TYPES
    if not selected:
        return None
    return {
        "reference_date": reference_date,
        "standard_contract": {
            "law": LABOR,
            "article": "제17조",
            "template_url": STANDARD_CONTRACT_URL,
            "fields": ["임금의 구성·계산·지급방법", "소정근로시간", "휴일", "연차 유급휴가"],
        } if contract_review else None,
        "calculations": [
            {"calc_type": kind,
             "m3_status": "limited" if kind == "overtime" else "pending",
             **{key: list(value) if isinstance(value, tuple) else value
                for key, value in _REQUIREMENTS[kind].items() if key != "law_targets"},
             "law_targets": [{"law": law, "article": article}
                             for law, article in _REQUIREMENTS[kind]["law_targets"]]}
            for kind in selected
        ],
    }


def prepare_overtime_inputs(
    confirmed, *, reference_date=None, law_result=None, m3_result=None, monthly_base_salary_confirmed=False,
):
    """M1이 확인한 사실로 주간 연장근로 계산 호출 인자를 준비한다.

    monthly_base_salary_confirmed는 해당 기간의 문서 후보를 월 기본급으로
    확인했다는 뜻이다. 직접 확인해 넘긴 base_salary가 있으면 그 값을 사용한다.
    """
    if confirmed.get("base_salary") is None and monthly_base_salary_confirmed is True:
        salary = _document_base_salary(m3_result)
        if salary is not None:
            confirmed = {**confirmed, "base_salary": salary}
    requirements = {
        "base_salary": lambda value: _nonnegative(value) and value > 0,
        "overtime_hours": _nonnegative,
        "employee_count": lambda value: type(value) is int and value >= 5,
        "ordinary_monthly_basis_hours": lambda value: _nonnegative(value) and value > 0,
        "applicability_confirmed": lambda value: value is True,
        "ordinary_wage_confirmed": lambda value: value is True,
        "base_salary_is_monthly_ordinary_wage": lambda value: value is True,
        "article_56_applies": lambda value: value is True,
        "daytime_overtime_only": lambda value: value is True,
    }
    if confirmed.get("actual_paid") is not None:
        requirements.update(actual_paid=_nonnegative, actual_paid_same_scope_confirmed=lambda value: value is True)
    values = {**confirmed, "reference_date": reference_date, "law_result": law_result}
    as_of = _iso_date(reference_date)
    checks = {**requirements, "reference_date": lambda _: as_of is not None,
              "law_result": lambda result: _overtime_law_matches(result, as_of)}
    missing = [key for key in checks if values.get(key) is None]
    unsupported = [key for key, valid in checks.items() if values.get(key) is not None and not valid(values[key])]
    m3_kwargs = None
    if not missing and not unsupported:
        inputs = {key: values[key] for key in checks if key != "employee_count"}
        for key, value in inputs.items():
            if isinstance(value, float) and "e" in str(value):
                inputs[key] = format(Decimal(str(value)), "f")
        m3_kwargs = {"calc_type": "overtime", "inputs": inputs}
    return {"m3_kwargs": m3_kwargs, "missing_inputs": missing, "unsupported_inputs": unsupported}


def _iso_date(value):
    parsed = api_date(value) if isinstance(value, str) else None
    return parsed if parsed and parsed.isoformat() == value else None


def _overtime_law_matches(result, as_of):
    if not isinstance(result, dict) or result.get("status") != "success":
        return False
    data, sources = result.get("data"), result.get("sources")
    if not isinstance(data, dict) or not isinstance(sources, list) or any(not isinstance(s, dict) for s in sources):
        return False
    if as_of is None or data.get("reference_date") != as_of.isoformat():
        return False
    for source in sources:
        if (source.get("law") != LABOR or re.sub(r"\s", "", str(source.get("article"))) != "제56조"
                or source.get("verified") != "verified"):
            continue
        try:
            url = urlsplit(str(source.get("url", "")))
        except ValueError:
            continue
        if url.scheme != "https" or url.hostname not in {"law.go.kr", "www.law.go.kr"}:
            continue
        effective = _iso_date(source.get("effective_date"))
        if effective is None:
            return False
        if effective <= as_of:
            return True
    return False


def _document_base_salary(result):
    if not isinstance(result, dict) or result.get("status") != "success":
        return None
    data = result.get("data")
    facts = data.get("facts") if isinstance(data, dict) else None
    if not isinstance(facts, list):
        return None

    amounts = set()
    for fact in facts:
        if not isinstance(fact, dict) or fact.get("field") != "base_salary":
            continue
        if fact.get("unit") not in ("원/월", "원"):
            return None
        value = fact.get("value")
        if isinstance(value, str):
            value = value.strip()
            if not re.fullmatch(r"[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+", value):
                return None
            try:
                value = int(value.replace(",", ""))
            except ValueError:
                return None
        if type(value) is not int or not _nonnegative(value) or value == 0:
            return None
        amounts.add(value)
    return amounts.pop() if len(amounts) == 1 else None


def _nonnegative(value):
    if type(value) not in (int, float) or value < 0:
        return False
    try:
        return isfinite(value)
    except OverflowError:
        return False
