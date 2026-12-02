"""OCR 분기 검증. 실제 모델 검증은 별도 integration 테스트로 실행한다."""

import os
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import extract
from ocr import OcrError, OcrResult, recognize_pdf_page
from test_extract import make_pdf


def test_only_empty_pages_use_ocr(tmp_path, monkeypatch):
    path = tmp_path / "mixed.pdf"
    make_pdf(path, ["Original", None, "Last"])
    called = []

    def recognize(path, number):
        called.append(number)
        return OcrResult(text="인식된 글자", confidence=0.9)

    monkeypatch.setattr(extract, "recognize_pdf_page", recognize)
    result = extract.extract_pdf_pages(path)
    assert called == [2]
    assert [p.extraction_method for p in result.data.pages] == ["text", "ocr", "text"]
    assert result.data.pages[1].raw_text == "인식된 글자"
    assert result.data.pages[1].ocr_confidence == 0.9
    assert result.data.pages[0].raw_text.strip() == "Original"


def test_ocr_failure_preserves_pages(tmp_path, monkeypatch):
    path = tmp_path / "failure.pdf"
    make_pdf(path, ["Keep", None])

    def fail(*args):
        raise OcrError("모델 로딩 실패")

    monkeypatch.setattr(extract, "recognize_pdf_page", fail)
    result = extract.extract_pdf_pages(path)
    assert result.status == "error"
    assert result.data.page_count == 2
    assert result.data.pages[0].raw_text.strip() == "Keep"
    assert result.data.pages[1].error == "모델 로딩 실패"


def test_empty_ocr_is_not_execution_error(tmp_path, monkeypatch):
    path = tmp_path / "blank.pdf"
    make_pdf(path, [None])
    monkeypatch.setattr(extract, "recognize_pdf_page", lambda *args: OcrResult(text=""))
    result = extract.extract_pdf_pages(path)
    assert result.status == "empty"
    assert result.error is None
    assert result.missing_inputs


def test_force_ocr(tmp_path, monkeypatch):
    path = tmp_path / "text.pdf"
    make_pdf(path, ["Header"])
    monkeypatch.setattr(extract, "recognize_pdf_page", lambda *args: OcrResult(text="전체 본문"))
    assert extract.extract_pdf_pages(path, force_ocr=True).data.pages[0].raw_text == "전체 본문"


@pytest.mark.skipif(os.environ.get("RUN_OCR_INTEGRATION") != "1", reason="실제 한국어 OCR 모델 필요")
def test_real_korean_scanned_pdf(tmp_path):
    path = tmp_path / "scan.pdf"
    with Image.new("RGB", (1600, 700), "white") as image:
        font = ImageFont.truetype("C:/Windows/Fonts/malgun.ttf", 60)
        draw = ImageDraw.Draw(image)
        draw.text((80, 100), "근로계약서", font=font, fill="black")
        draw.text((80, 240), "월급 2500000원", font=font, fill="black")
        draw.text((80, 380), "근무시간 09:00-18:00", font=font, fill="black")
        image.save(path, "PDF", resolution=144)
    result = extract.extract_pdf_pages(path)
    assert result.status == "success", result.error
    page = result.data.pages[0]
    assert page.extraction_method == "ocr"
    assert "근로계약서" in page.raw_text
    assert "2500000" in page.raw_text.replace(",", "").replace(" ", "")
    assert page.ocr_confidence is not None


def test_ocr_exception_is_sanitized(tmp_path, monkeypatch):
    import ocr

    def fail():
        raise RuntimeError("sensitive internal path")

    monkeypatch.setattr(ocr, "_get_engine", fail)
    with pytest.raises(OcrError, match="OCR 실행에 실패") as error:
        recognize_pdf_page(tmp_path / "anything.pdf", 1)
    assert "sensitive" not in str(error.value)
