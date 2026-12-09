"""정확한 손계산, 입력 부족, 법령·문서 연결 경계를 검증한다. 법령 응답은 테스트 대역."""
from copy import deepcopy

import pytest

from test_extract import ROOT, load, assert_contract, m3

calc = load(ROOT / "3_analytics/calc.py", "test_m3_calc")


def test_conflicting_extracted_salary_is_not_auto_selected_even_if_field_confirmed():
    document=m3._result(['근로계약서\n월급 250만원','월 보수 300만원'],['text','text'],[])
    original=deepcopy(document)
    v=inputs()
    del v['ordinary_hourly_wage']
    v.update(document_result=document,confirmed_fact_fields=['monthly_salary'],
        ordinary_monthly_basis_hours=209,base_salary_is_monthly_ordinary_wage=True)
    result=calc.calculate_labor('overtime',v)
    assert_contract(result)
    assert result['status']=='missing_input' and 'expected_amount' not in result['data']
    assert any('상충값' in item for item in result['missing_inputs'])
    assert document==original


def law_result(article="제56조", law="근로기준법"):
    return {"status":"success", "data":{"reference_date":"2026-12-07"},
            "sources":[{"law":law, "article":article, "verified":"verified", "effective_date":"2026-10-08",
                        "url":f"https://www.law.go.kr/법령/{law}/{article}", "summary":"테스트 대역"}],
            "missing_inputs":[], "error":None}


def inputs(kind="overtime", mode=None):
    v = {"reference_date":"2026-12-07", "applicability_confirmed":True}
    if kind == "overtime":
        v.update(ordinary_hourly_wage="10,000", ordinary_wage_confirmed=True, article_56_applies=True,
                 daytime_overtime_only=True, overtime_hours="10", night_hours_22_to_06_confirmed=True,
                 night_hours="6", holiday_daily_hours_confirmed=True, holiday_daily_hours=[9,9],
                 weekly_holiday_eligible=True, weekly_holiday_not_already_included=True,
                 standard_40h_5day_basis_confirmed=True, weekly_scheduled_hours=20)
        v["law_result"] = law_result("제55조" if mode == "weekly_holiday" else "제56조")
    elif kind == "annual":
        v.update(unused_leave_payable_confirmed=True, daily_wage_basis_confirmed=True, unused_days="3.5", daily_leave_wage="80000")
        v["law_result"] = law_result("제60조")
    elif kind == "minwage":
        v.update(minimum_wage_rate_confirmed=True, included_wage_scope_confirmed=True, minimum_wage_hours_confirmed=True, single_rate_period_confirmed=True,
                 included_wage=2000000, minimum_wage_basis_hours=209, minimum_hourly_wage=10320, rate_year=2026)
        v["law_result"] = law_result("제6조", "최저임금법")
    else:
        v.update(article_79_applies=True, average_wage_confirmed=True, no_duplicate_compensation_confirmed=True,
                 compensation_days_confirmed=True, average_daily_wage=100000, paid_daily_wage=20000, compensation_days=5)
        v["law_result"] = law_result("제79조")
    if mode:
        v["mode"] = mode
    return v


@pytest.mark.parametrize("kind,mode,expected", [
    ("overtime","overtime",150000), ("overtime","night",30000),
    ("overtime","holiday",280000), ("overtime","weekly_holiday",40000),
    ("annual",None,280000), ("minwage",None,2156880), ("injury",None,240000),
])
def test_hand_calculated_amounts(kind, mode, expected):
    v = inputs(kind,mode)
    original = deepcopy(v)
    result = calc.calculate_labor(kind,v)
    assert_contract(result)
    assert result["status"] == "success"
    assert result["data"]["expected_amount"] == expected
    assert result["data"]["formula"] and result["data"]["rows"] and result["sources"]
    assert result["data"]["legal_judgment_performed"] is False
    assert v == original


def test_monthly_conversion_does_not_assume_209_and_rounds_only_total():
    v=inputs()
    del v["ordinary_hourly_wage"]
    v.update(base_salary=2500000, ordinary_monthly_basis_hours=200,
             base_salary_is_monthly_ordinary_wage=True, overtime_hours="0.01")
    result=calc.calculate_labor("overtime",v)
    assert result["data"]["expected_amount"] == 188  # 12500 * .01 * 1.5 = 187.5
    del v["ordinary_monthly_basis_hours"]
    result=calc.calculate_labor("overtime",v)
    assert result["status"] == "missing_input"
    assert "ordinary_monthly_basis_hours" in result["missing_inputs"]


@pytest.mark.parametrize("kind",["overtime","annual","minwage","injury"])
def test_missing_inputs_are_visible_and_never_success(kind):
    result=calc.calculate_labor(kind,{})
    assert_contract(result)
    assert result["status"] == "missing_input"
    assert {"reference_date","law_result","applicability_confirmed"} <= set(result["missing_inputs"])
    assert "expected_amount" not in result["data"]
    assert result["data"]["questions"]


@pytest.mark.parametrize("bad",[True,-1,"NaN","Infinity",float("nan"),"1e6","12,34","100원",[],{}])
def test_invalid_numbers_are_errors(bad):
    v=inputs(); v["overtime_hours"]=bad
    result=calc.calculate_labor("overtime",v)
    assert_contract(result)
    assert result["status"] == "error"


def test_zero_hours_and_same_scope_difference():
    v=inputs(); v.update(overtime_hours=0,actual_paid=0,actual_paid_same_scope_confirmed=True)
    result=calc.calculate_labor("overtime",v)
    assert result["data"]["expected_amount"] == 0
    v.update(overtime_hours=10,actual_paid=100000)
    result=calc.calculate_labor("overtime",v)
    assert result["data"]["shortfall_amount"] == "50000.0"
    v["actual_paid_same_scope_confirmed"]=False
    assert calc.calculate_labor("overtime",v)["status"] == "missing_input"


@pytest.mark.parametrize("change",["unverified","wrong_article","future","wrong_date","false_applicability","bad_domain"])
def test_unusable_law_match_cannot_authorize_calculation(change):
    v=inputs(); s=v["law_result"]["sources"][0]
    if change=="unverified":s["verified"]="unknown"
    elif change=="wrong_article":s["article"]="제17조"
    elif change=="future":s["effective_date"]="2027-01-01"
    elif change=="wrong_date":v["law_result"]["data"]["reference_date"]="2026-12-06"
    elif change=="bad_domain":s["url"]="https://www.law.go.kr.evil.test/a"
    else:v["applicability_confirmed"]=False
    assert calc.calculate_labor("overtime",v)["status"] == "missing_input"


def test_actual_document_facts_require_confirmation_and_preserve_provenance():
    v=inputs(); del v["ordinary_hourly_wage"]
    v.update(document_result=m3.extract_document_facts("f",str(ROOT/"3_analytics/tests/fixtures/contract.pdf")),
             ordinary_monthly_basis_hours=200,base_salary_is_monthly_ordinary_wage=True)
    assert calc.calculate_labor("overtime",v)["status"] == "missing_input"
    v["confirmed_fact_fields"]=["monthly_salary"]
    result=calc.calculate_labor("overtime",v)
    assert result["status"] == "success"
    assert result["data"]["expected_amount"] == 187500
    assert result["data"]["document_evidence"][0]["page"] == 1
    v["document_result"]["data"]["facts"].append({"field":"monthly_salary","value":"999999","unit":"원/월"})
    assert calc.calculate_labor("overtime",v)["status"] == "missing_input"


def test_rate_year_and_special_scope_are_not_guessed():
    v=inputs("minwage"); v["rate_year"]=2025
    assert calc.calculate_labor("minwage",v)["status"] == "error"
    v=inputs("overtime","weekly_holiday"); v["weekly_scheduled_hours"]=45
    assert calc.calculate_labor("overtime",v)["status"] == "error"
    v=inputs("injury"); v["compensation_days"]="0.5"
    assert calc.calculate_labor("injury",v)["status"] == "error"


def test_holiday_needs_daily_breakdown_not_period_total():
    v=inputs("overtime","holiday"); del v["holiday_daily_hours"]
    assert "holiday_daily_hours" in calc.calculate_labor("overtime",v)["missing_inputs"]
    v["holiday_daily_hours"]=[25]
    assert calc.calculate_labor("overtime",v)["status"] == "error"


def test_public_boundary_and_m1_registry():
    assert calc.calculate_labor("severance",{})["status"] == "error"
    assert calc.calculate_labor("annual",None)["status"] == "error"
    registry=load(ROOT/"1_agent_backend/agent/tools.py","test_calc_registry").get_registered_tools()
    assert registry["calculate_labor"]("annual",{})["status"] == "missing_input"


@pytest.mark.parametrize("kind,mode,flag",[("overtime",None,"article_56_applies"),("overtime","weekly_holiday","weekly_holiday_eligible"),("injury",None,"article_79_applies")])
def test_confirmed_inapplicable_is_empty(kind,mode,flag):
    v=inputs(kind,mode); v[flag]=False
    result=calc.calculate_labor(kind,v)
    assert result["status"] == "empty"
    assert "expected_amount" not in result["data"]


def test_invalid_nested_inputs_return_tool_errors():
    for field, value in [("mode",[]),("law_result",[]),("document_result",[]),("confirmed_fact_fields",[[]]),("reference_date","2026-02-30")]:
        v=inputs(); v[field]=value
        assert calc.calculate_labor("overtime",v)["status"] == "error"


@pytest.mark.parametrize("reference,year,hourly,monthly",[("2026-12-31",2026,"10320",2156880),("2027-01-01",2027,"10700",2236300)])
def test_official_rate_selected_by_effective_date(reference,year,hourly,monthly):
    v=inputs("minwage")
    del v["minimum_hourly_wage"]
    del v["rate_year"]
    v["reference_date"]=reference
    v["law_result"]["data"]["reference_date"]=reference
    result=calc.calculate_labor("minwage",v)
    assert_contract(result)
    assert result["status"] == "success"
    assert result["data"]["expected_amount"] == monthly
    assert result["data"]["minimum_wage_reference"]["year"] == year
    assert result["data"]["minimum_wage_reference"]["applicable_hourly_wage"] == hourly


def test_next_year_rate_must_not_be_applied_early_or_old_rate_late():
    v=inputs("minwage"); v["minimum_hourly_wage"]=10700
    assert calc.calculate_labor("minwage",v)["status"] == "error"
    v=inputs("minwage"); v["reference_date"]="2027-01-01"; v["rate_year"]=2027
    v["law_result"]["data"]["reference_date"]="2027-01-01"
    assert calc.calculate_labor("minwage",v)["status"] == "error"


def test_unpublished_year_is_missing_and_reduction_requires_confirmation():
    v=inputs("minwage"); v["reference_date"]="2028-01-01"
    v["law_result"]["data"]["reference_date"]="2028-01-01"
    result=calc.calculate_labor("minwage",v)
    assert result["status"] == "missing_input" and "expected_amount" not in result["data"]
    v=inputs("minwage"); del v["minimum_hourly_wage"]
    v["minimum_wage_reduction_factor"]="0.9"
    assert "minimum_wage_reduction_confirmed" in calc.calculate_labor("minwage",v)["missing_inputs"]
    v["minimum_wage_reduction_confirmed"]=True
    result=calc.calculate_labor("minwage",v)
    assert result["status"] == "success"
    assert result["data"]["minimum_wage_reference"]["applicable_hourly_wage"] == "9288.0"


def test_docx_calculation_preserves_logical_location():
    v=inputs();del v['ordinary_hourly_wage']
    v.update(document_result=m3.extract_document_facts('f',str(ROOT/'3_analytics/samples/privacy_contract.docx')),
             confirmed_fact_fields=['monthly_salary'],ordinary_monthly_basis_hours=200,
             base_salary_is_monthly_ordinary_wage=True)
    result=calc.calculate_labor('overtime',v)
    assert result['status']=='success'
    item=result['data']['document_evidence'][0]
    assert item['location_basis']=='docx_block' and item['source_format']=='docx'
    assert item['source_location']['kind']=='table_row'
    assert item['source_location']['physical_page'] is None
