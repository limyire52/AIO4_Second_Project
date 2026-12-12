from importlib import import_module
from types import SimpleNamespace

comparison = import_module("1_agent_backend.agent.contract_payslip_comparison")


def test_compares_uploaded_contract_and_payslip(monkeypatch):
    extractor = import_module("3_analytics.payslip_v2.extractor")
    monkeypatch.setattr(extractor, "extract_payslip", lambda data: {
        "지급": [{"항목": "기본급", "금액": 2100000}],
        "기본정보": {"귀속연월": "2026-05"},
    })
    state = {"payload": {"question": "계약서와 급여명세서 대조: 이거입니다"},
             "documents": {
                 "contract": SimpleNamespace(data={"kind": "contract", "facts": [
                     {"field": "monthly_salary", "value": "2,000,000원"},
                     {"field": "contract_period", "value": "2026-01-01~2026-12-31"}]}),
                 "payslip": SimpleNamespace(data={"kind": "payslip"}, model_dump=lambda: {})},
             "response": {"status": "failed"}}
    assert comparison.eligible(state)
    result = comparison.review(state)
    assert result["status"] == "partial"
    assert "100,000원" in result["answer"]
    assert "지급 부족 여부" in result["answer"]


def test_standard_contract_wage_is_found_but_period_mismatch_blocks_comparison(monkeypatch):
    extractor = import_module("3_analytics.payslip_v2.extractor")
    monkeypatch.setattr(extractor, "extract_payslip", lambda data: {
        "지급": [{"항목": "기본급", "금액": 2750000}],
        "기본정보": {"귀속연월": "2025-07"},
    })
    state = {"documents": {
        "contract": SimpleNamespace(data={"kind": "contract", "facts": [], "masked_pages": [
            "근로계약기간 : 2026년 07월 01일부터\n6. 임금\n- 월(일, 시간)급 : 200,000원"]}),
        "payslip": SimpleNamespace(data={"kind": "payslip"}, model_dump=lambda: {})},
        "response": {}}
    result = comparison.review(state)
    assert "임금 금액은 있지만 적용 기간이 달라" in result["headline"]
    assert "200,000원" in result["answer"] and "2,750,000원" in result["answer"]
    assert "2026-07" in result["answer"] and "2025-07" in result["answer"]
