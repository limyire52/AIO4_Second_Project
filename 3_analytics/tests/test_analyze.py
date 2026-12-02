"""기초 항목 추출·원문 연결·중복 방지·법령 연결 계약 회귀 테스트."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from analyze import RULES, analyze_document, analyze_text, classify
from extract import ExtractionResult, PdfData, PdfPage
from schemas import AnalysisResult, build_legal_review_request
from test_extract import make_pdf


def test_contract_amount_and_evidence():
    text = "근로계약서\n월급: 250만원\n근무시간: 09:00~18:00\n휴게시간: 12:00~13:00"
    result = analyze_text(text, kind="contract")
    assert result.status == "success"
    facts = {f.field: f for f in result.data.facts}
    assert facts["monthly_salary"].value == "2500000"
    assert facts["work_hours"].value == "09:00~18:00"
    for fact in result.data.facts:
        assert text[fact.start:fact.end] == fact.raw_text
        assert fact.source == "user_statement"
        assert fact.page is None
    assert "base_salary" in result.data.unextracted_fields
    assert "monthly_salary" not in result.data.unextracted_fields


def test_payslip_components_are_distinct():
    result = analyze_text("급여명세서 기본급 2,500,000원 연장근로수당 100000원 공제합계 200000원 실지급액 2400000원", kind="payslip")
    assert {f.field: f.value for f in result.data.facts} == {
        "base_salary": "2500000", "overtime_pay": "100000",
        "deductions": "200000", "net_pay": "2400000",
    }
    assert result.sources == []


def test_actual_work_no_automatic_legal_calculation():
    result = analyze_text("근무일자 2026-12-01 근무시간 09:00-20:00 휴게시간 60분 연장근로시간 2시간")
    values = {f.field: f.value for f in result.data.facts}
    assert values["work_date"] == "2026-12-01"
    assert values["break_minutes"] == "60"
    assert values["overtime_hours"] == "2"
    assert "overtime_pay" not in values


def test_classification_is_conservative():
    assert classify("근로계약서 월급 250만원") == "contract"
    assert classify("프로젝트 평가서") == "unknown"
    assert classify("근로계약서 급여명세서") == "unknown"
    assert analyze_text("프로젝트 평가서", kind="auto").status == "missing_input"
    assert analyze_text("", kind="contract").status == "missing_input"
    assert analyze_text("내용", kind="other").status == "error"


def test_unrecognized_is_not_legal_absence():
    result = analyze_text("임금은 별첨 참조", kind="contract")
    assert result.status == "empty"
    assert "monthly_salary" in result.data.unextracted_fields
    assert result.data.warnings


@pytest.mark.parametrize("text,kind,field", [
    ("근무일자 2026-02-30", "work_record", "work_date"),
    ("귀속월 2026-99", "payslip", "payment_period"),
    ("계약기간 2027-01-01~2026-01-01", "contract", "contract_period"),
    ("월급 2,50원", "contract", "monthly_salary"),
    ("근무시간 25:00~30:00", "work_record", "work_hours"),
])
def test_invalid_values_are_not_promoted_to_facts(text, kind, field):
    result = analyze_text(text, kind=kind)
    assert all(f.field != field for f in result.data.facts)
    assert field in result.data.unextracted_fields


def test_ocr_provenance_and_page(monkeypatch):
    import analyze

    extracted = ExtractionResult(status="success", data=PdfData(
        filename="contract.pdf", page_count=1,
        pages=[PdfPage(page=1, raw_text="근로계약서 월급 250만원", extraction_method="ocr")],
    ))
    monkeypatch.setattr(analyze, "extract_pdf_pages", lambda path: extracted)
    result = analyze._analyze(extracted.data.pages, "doc_test", "auto")
    fact = result.data.facts[0]
    assert fact.source == "document" and fact.page == 1
    assert fact.extraction_method == "ocr" and fact.needs_review


def test_pdf_pipeline_with_mocked_ocr(tmp_path, monkeypatch):
    import extract
    from ocr import OcrResult

    path = tmp_path / "scan.pdf"
    make_pdf(path, [None])
    monkeypatch.setattr(extract, "recognize_pdf_page", lambda *args: OcrResult(text="급여명세서 기본급 2500000원"))
    result = analyze_document(path)
    assert result.status == "success"
    assert result.data.kind == "payslip"
    assert result.data.facts[0].needs_review
    assert analyze_document(tmp_path / "missing.pdf").status == "error"


def test_no_duplicate_fields_or_fact_ids():
    assert len({r.field for r in RULES}) == len(RULES)
    result = analyze_text("월급 250만원\n월급 260만원", kind="contract")
    assert len(result.data.facts) == 2  # 서로 다른 원문을 덮어쓰지 않는다.
    assert len({f.fact_id for f in result.data.facts}) == 2
    assert result == analyze_text("월급 250만원\n월급 260만원", kind="contract")


def test_legal_request_round_trip_and_deduplication():
    result = analyze_text("월급 250만원", kind="contract")
    result = AnalysisResult.model_validate_json(result.model_dump_json())
    request = build_legal_review_request([result, result], "2026-12-02")
    assert len(request.analyses) == 1
    assert request.review_topics == ["임금"]
    assert request.analyses[0].unextracted_fields
    with pytest.raises(ValueError):
        build_legal_review_request([result], "not-a-date")
    with pytest.raises(ValueError):
        build_legal_review_request([AnalysisResult(status="error", error="실패")], "2026-12-02")
    different = result.model_copy(deep=True)
    different.data.facts[0].value = "1"
    with pytest.raises(ValueError, match="서로 다릅니다"):
        build_legal_review_request([result, different], "2026-12-02")
