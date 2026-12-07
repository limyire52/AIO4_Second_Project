"""제품 코드와 분리된 M3 검증. 가상 개인정보만 사용한다."""
import importlib.util
import json
import os
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfWriter

ROOT = Path(__file__).resolve().parents[2]


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


m3 = load(ROOT / "3_analytics/extract.py", "test_m3_extract")
contracts = load(ROOT / "1_agent_backend/schemas/contracts.py", "test_contracts")
contracts.ToolResponse.model_rebuild(_types_namespace=vars(contracts))


def blank_pdf(path, pages=1, password=None):
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(595, 842)
    if password:
        writer.encrypt(password)
    writer.write(path)


def assert_contract(result):
    contracts.ToolResponse.model_validate(result)
    assert set(result) == {"status", "data", "sources", "missing_inputs", "error"}


def test_actual_korean_pdf():
    path = Path(__file__).parent / "fixtures/contract.pdf"
    result = m3.extract_document_facts("f_test", str(path))
    assert_contract(result)
    assert result["status"] == "success"
    assert result["data"]["kind"] == "contract"
    facts = {f["field"]: f for f in result["data"]["facts"]}
    assert facts["monthly_salary"]["value"] == "2500000"
    assert facts["work_hours"]["value"] == "09:00~18:00"
    assert facts["contract_period"]["page"] == 2
    assert facts["contract_period"]["value"] == "2026-01-01~2026-12-31"
    assert result["data"]["masked"] is True
    assert result["data"]["privacy_review_required"] is True
    payload = json.dumps(result, ensure_ascii=False)
    assert "홍길동" not in payload and "900101-1234567" not in payload
    assert "2500000" in payload


def test_names_and_identifiers_across_pages():
    original = ["성명: 홍길동\n주민번호: 900101-1234567\n휴대폰: 010-1234-5678\n계좌번호: 123456789012\n이메일: dummy@example.com\n주소: 서울시 가상구 테스트로 1",
                "홍길동\n월급: 250만원\n계약기간: 2026-01-01~2026-12-31"]
    masked = "\n".join(m3._mask_pages(original))
    for private in ("홍길동", "900101", "010-1234", "123456789012", "dummy@", "서울시"):
        assert private not in masked
    assert "월급: 250만원" in masked
    assert "2026-01-01~2026-12-31" in masked


def test_payslip_fields_and_no_assumed_values():
    result = m3._result(["급여명세서\n기본급 2,500,000원\n실지급액 2,300,000원\n귀속월 2026-11"], ["text"], [])
    assert_contract(result)
    assert result["data"]["kind"] == "payslip"
    assert {f["field"] for f in result["data"]["facts"]} == {"base_salary", "net_pay", "payment_period"}
    assert result["sources"] == []


def test_ocr_pages_keep_numbers(tmp_path, monkeypatch):
    path = tmp_path / "scan.pdf"
    blank_pdf(path, 2)
    calls = []

    def recognize(path, number):
        calls.append(number)
        return "급여명세서 기본급 2500000원" if number == 2 else ""

    monkeypatch.setattr(m3, "_ocr_page", recognize)
    result = m3.extract_document_facts("f_scan", str(path))
    assert result["status"] == "success"
    assert calls == [1, 2]
    fact = result["data"]["facts"][0]
    assert fact["page"] == 2 and fact["needs_review"]
    assert fact["extraction_method"] == "ocr"
    assert result["missing_inputs"]


def test_text_pages_do_not_call_ocr(monkeypatch):
    def fail(*args):
        raise AssertionError("텍스트 페이지에 OCR 호출")

    monkeypatch.setattr(m3, "_ocr_page", fail)
    result = m3.extract_document_facts("f_text", str(Path(__file__).parent / "fixtures/contract.pdf"))
    assert result["status"] == "success"


def test_ocr_failure_is_error_not_empty(tmp_path, monkeypatch, caplog):
    path = tmp_path / "private_name.pdf"
    blank_pdf(path)

    def fail(*args):
        raise RuntimeError("홍길동 900101-1234567 private_name.pdf")

    monkeypatch.setattr(m3, "_ocr_page", fail)
    result = m3.extract_document_facts("f_fail", str(path))
    assert_contract(result)
    assert result["status"] == "error"
    assert result["data"]["pages"] == 1
    assert "홍길동" not in caplog.text + json.dumps(result, ensure_ascii=False)
    assert "private_name" not in caplog.text


@pytest.mark.parametrize("file_id,file_path,status", [
    ("f_1", None, "missing_input"), ("", None, "error"),
    ("f_1", "https://example.com/test.pdf", "error"),
    ("f_1", "does-not-exist.pdf", "error"),
    (None, None, "error"),
])
def test_input_contract(file_id, file_path, status):
    result = m3.extract_document_facts(file_id, file_path)
    assert_contract(result)
    assert result["status"] == status
    assert result["data"] == {}


def test_encrypted_and_invalid_and_oversized(tmp_path):
    path = tmp_path / "locked.pdf"
    blank_pdf(path, password="dummy")
    assert m3.extract_document_facts("f", str(path))["status"] == "error"
    path.write_bytes(b"%PDF-1.7 invalid")
    assert m3.extract_document_facts("f", str(path))["status"] == "error"
    with path.open("wb") as output:
        output.truncate(20 * 1024 * 1024 + 1)
    assert "20MB" in m3.extract_document_facts("f", str(path))["error"]


def test_empty_and_unknown_and_invalid_date():
    result = m3._result([""], ["ocr"], [])
    assert result["status"] == "empty" and result["error"] is None
    result = m3._result(["프로젝트 평가서"], ["text"], [])
    assert result["status"] == "empty"
    assert result["data"]["kind"] == "unknown"
    assert m3._result(["급여명세서 귀속월 2026-99"], ["text"], [])["data"]["facts"] == []


def test_actual_m1_tool_registry():
    tools = load(ROOT / "1_agent_backend/agent/tools.py", "test_m1_tools").get_registered_tools()
    result = tools["extract_document_facts"]("f", str(Path(__file__).parent / "fixtures/contract.pdf"))
    assert_contract(result)
    assert result["status"] == "success"


@pytest.mark.skipif(os.getenv("RUN_OCR_INTEGRATION") != "1", reason="실제 모델 다운로드 필요")
def test_real_korean_scan(tmp_path):
    path = tmp_path / "scan.pdf"
    with Image.new("RGB", (1600, 700), "white") as image:
        draw = ImageDraw.Draw(image)
        font = ImageFont.truetype("C:/Windows/Fonts/malgun.ttf", 60)
        for y, text in [(70, "근로계약서"), (220, "성명: 홍길동"), (370, "월급 2500000원")]:
            draw.text((70, y), text, font=font, fill="black")
        image.save(path, "PDF", resolution=144)
    result = m3.extract_document_facts("f_ocr", str(path))
    assert result["status"] == "success", result["error"]
    assert result["data"]["kind"] == "contract"
    assert result["data"]["facts"][0]["value"] == "2500000"
    assert result["data"]["facts"][0]["needs_review"] is True
