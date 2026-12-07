"""급여명세서 기재 점검. 위법 판단과 계산을 하지 않는지 회귀 검증한다."""
import json

import pytest

from test_extract import ROOT, load, m3, assert_contract

common = load(ROOT / "3_analytics/document_check.py", "payslip_test_common")
checker = load(ROOT / "3_analytics/document_check.py", "test_payslip_check_module")


def check(texts, methods=None, failures=None):
    pages = texts if isinstance(texts, list) else [texts]
    masked = m3._mask_pages(pages)
    result = checker.check_payslip(masked, methods or ["text"] * len(pages), "payslip", failures or [], common)
    return {i["field"]: i for i in result["items"]}


def test_six_official_groups_with_separate_deduction_total():
    text = "\n".join([
        "급여명세서", "성명: 김샘플", "지급일: 2026-11-25", "지급합계: 2800000원",
        "기본급: 2500000원", "계산방법: 12시간 x 12000원 x 1.5",
        "소득세: 100000원", "공제합계: 250000원",
    ])
    items = check(text)
    assert len(items) == 7
    assert all(i["status"] == "present" for i in items.values())
    assert "김샘플" not in json.dumps(items, ensure_ascii=False)
    assert "[이름]" in items["employee_identity"]["evidence"][0]["raw_text"]


def test_period_is_not_payment_date_and_net_is_not_gross():
    items = check("급여명세서\n귀속월: 2026-11\n실지급액: 2550000원\n기본급: 2500000원")
    assert items["payment_date"]["status"] == "missing"
    assert items["gross_pay"]["status"] == "missing"
    assert items["wage_components"]["status"] == "present"


def test_conditional_absence_is_not_a_legal_missing_claim():
    items = check("급여명세서\n기본급: 2500000원")
    for field in ("calculation_method", "deduction_items", "deduction_total"):
        assert items[field]["status"] == "needs_review"
        assert "법령 담당" in items[field]["message"]


def test_blank_fields_and_bad_date():
    items = check("급여명세서\n성명: ____\n지급일: 2026-02-30\n지급합계: ____원\n공제합계: ____원")
    assert items["employee_identity"]["status"] == "blank"
    assert items["payment_date"]["status"] == "needs_review"
    assert items["gross_pay"]["status"] == "blank"
    assert items["deduction_total"]["status"] == "blank"
    assert check("급여명세서\n지급일: 매월99일")["payment_date"]["status"] == "needs_review"


def test_no_next_field_as_identity_value():
    items = check("급여명세서\n성명:\n귀속월: 2026-11\n기본급: 2500000원")
    assert items["employee_identity"]["status"] == "blank"


@pytest.mark.parametrize("method", ["text", "ocr"])
def test_deduction_total_is_not_item_details(method):
    items = check("급여명세서\n공제합계: 250000원", [method])
    assert items["deduction_total"]["status"] == "present"
    assert items["deduction_items"]["status"] == ("unreadable" if method == "ocr" else "needs_review")


def test_ocr_or_unreadable_pages_prevent_missing_claim():
    items = check(["급여명세서\n기본급: 2500000원", ""], ["text", "ocr"])
    assert items["payment_date"]["status"] == "unreadable"
    items = check("급여명세서\n지급합계: 2800000원", ["ocr"])
    assert items["gross_pay"]["needs_review"]


def test_employee_number_and_birth_date_masking():
    raw = "급여명세서\n사원번호: EMP001\n생년월일: 1990-01-01\n기본급: 2500000원"
    masked = "\n".join(m3._mask_pages([raw]))
    assert "EMP001" not in masked and "1990-01-01" not in masked
    assert "2500000원" in masked
    assert check(raw)["employee_identity"]["status"] == "present"


def test_real_sample_payload_and_no_legal_findings():
    result = m3.extract_document_facts("f", str(ROOT / "3_analytics/samples/privacy_payslip.pdf"))
    assert_contract(result)
    assert result["status"] == "success"
    assert len(result["data"]["facts"]) == 7
    assert not result["data"]["contract_review"]["applied"]
    review = result["data"]["payslip_review"]
    assert review["applied"] and review["legal_judgment_performed"] is False
    items = {i["field"]: i for i in review["items"]}
    assert items["payment_date"]["status"] == "missing"
    assert items["deduction_items"]["status"] == "needs_review"
    assert "이샘플" not in json.dumps(review, ensure_ascii=False)
    assert result["sources"] == []


def test_contract_is_not_payslip():
    review = checker.check_payslip(["근로계약서"], ["text"], "contract", [], common)
    assert not review["applied"] and review["items"] == []
