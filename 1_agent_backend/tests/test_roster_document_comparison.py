from importlib import import_module
from types import SimpleNamespace

import pytest

comparison = import_module("1_agent_backend.agent.roster_document_comparison")
router = import_module("1_agent_backend.api.router")


def test_contract_rate_is_compared_without_changing_roster_calculation():
    payroll = {"hourly_wage": "12000", "expected_amount": 96000}
    document = {"data": {"kind": "contract", "facts": [
        {"field": "hourly_wage", "value": "11,000원"}]}}
    result = comparison.compare(payroll, document)
    assert "다릅니다" in result["headline"]
    assert "11,000원" in result["answer"] and "12,000원" in result["answer"]
    assert payroll["expected_amount"] == 96000


def test_standard_contract_wage_is_reported_with_ambiguous_unit():
    result = comparison.compare({"hourly_wage": "12000", "records": [{"date": "2026-07-14"}]},
        {"data": {"kind": "contract", "facts": [], "masked_pages": [
            "근로계약기간 : 2026년 07월 01일부터\n- 월(일, 시간)급 : 200,000원"]}})
    assert "임금 금액은 찾았지만" in result["headline"]
    assert "200,000원" in result["answer"]


def test_payslip_requires_matching_period(monkeypatch):
    extractor = import_module("3_analytics.payslip_v2.extractor")
    monkeypatch.setattr(extractor, "extract_payslip", lambda data: {
        "기본정보": {"귀속연월": "2026-11"}, "지급": []})
    result = comparison.compare({"records": [{"date": "2026-12-14"}]},
                                {"data": {"kind": "payslip"}})
    assert "기간을 맞춰야" in result["headline"]
    assert result["choices"][0]["value"] == "계산식 보기"


def test_payslip_heading_supplies_period_when_structured_period_is_missing(monkeypatch):
    extractor = import_module("3_analytics.payslip_v2.extractor")
    monkeypatch.setattr(extractor, "extract_payslip", lambda data: {
        "기본정보": {"귀속연월": None}, "지급": [{"항목": "연장근로수당", "금액": 90000}]})
    result = comparison.compare({"records": [{"date": "2026-12-14"}],
                                 "components": {"overtime": 30000}},
                                {"data": {"kind": "payslip", "masked_pages": [
                                    "2026년 12월 임금명세서"]}})
    assert "같은 귀속월" in result["headline"]


def test_payslip_shows_components_without_claiming_shortage(monkeypatch):
    extractor = import_module("3_analytics.payslip_v2.extractor")
    monkeypatch.setattr(extractor, "extract_payslip", lambda data: {
        "기본정보": {"귀속연월": "2026-12"},
        "지급": [{"항목": "연장근로수당", "금액": 90000}]})
    result = comparison.compare({"records": [{"date": "2026-12-14"}],
                                 "components": {"overtime": 30000}},
                                {"data": {"kind": "payslip"}})
    assert "30,000원" in result["answer"] and "90,000원" in result["answer"]
    assert "미지급액을 확정할 수 없습니다" in result["answer"]


def test_endpoint_uses_saved_roster_and_authorized_upload(monkeypatch):
    monkeypatch.setattr(router, "cleanup_expired", lambda: None)
    monkeypatch.setattr(router, "load_session", lambda session_id: {"request": {
        "_roster_state": {"worker_ref": "selected"}, "_roster_comparison_ready": True,
        "thread_id": "thread", "case_id": "case"}})
    monkeypatch.setattr(router, "authorized_file", lambda file_id, token: "authorized" if token == "valid" else None)
    monkeypatch.setattr(router, "load_extraction", lambda file_id, path: {"data": {
        "kind": "contract", "facts": [{"field": "hourly_wage", "value": "12,000원"}]}})
    monkeypatch.setattr(router, "SQLiteCaseRepository", lambda: SimpleNamespace(load=lambda thread: SimpleNamespace(
        case_id="case", thread_id="thread", calc_result={"hourly_wage": "12000"})))
    result = router.compare_roster_document("session", router.RosterDocumentComparisonRequest(
        file_id="file", file_access_token="valid"))
    assert "일치합니다" in result.headline
    with pytest.raises(router.HTTPException) as error:
        router.compare_roster_document("session", router.RosterDocumentComparisonRequest(
            file_id="file", file_access_token="invalid"))
    assert error.value.status_code == 403
