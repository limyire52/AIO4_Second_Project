"""외부 API 없이 실제 PDF를 만들어 추출 결과를 검사한다."""

import sys
from pathlib import Path

import pytest
from pypdf import PdfWriter
from pypdf.generic import (
    DecodedStreamObject, DictionaryObject, NameObject,
)

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from extract import extract_pdf_pages  # noqa: E402


def make_pdf(path, texts, password=None):
    writer = PdfWriter()
    for text in texts:
        page = writer.add_blank_page(width=595, height=842)
        if text is None:
            continue
        font = DictionaryObject({
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        })
        page[NameObject("/Resources")] = DictionaryObject({
            NameObject("/Font"): DictionaryObject({NameObject("/F1"): font}),
        })
        stream = DecodedStreamObject()
        stream.set_data(f"BT /F1 12 Tf 40 780 Td ({text}) Tj ET".encode("ascii"))
        page[NameObject("/Contents")] = writer._add_object(stream)
    if password:
        writer.encrypt(password)
    with path.open("wb") as output:
        writer.write(output)


def test_actual_text_and_original_page_numbers(tmp_path):
    path = tmp_path / "contract.pdf"
    make_pdf(path, ["Salary 2500000", None, "Hours 09:00-18:00"])
    result = extract_pdf_pages(path, use_ocr=False)
    assert result.status == "success"
    assert result.data.page_count == 3
    assert [p.page for p in result.data.pages] == [1, 2, 3]
    assert "Salary 2500000" in result.data.pages[0].raw_text
    assert result.data.pages[1].raw_text == ""
    assert "Hours 09:00-18:00" in result.data.pages[2].raw_text
    assert result.missing_inputs == ["2쪽의 텍스트 또는 OCR 결과"]
    assert extract_pdf_pages(path, use_ocr=False) == result


def test_blank_pdf_is_empty(tmp_path):
    path = tmp_path / "blank.pdf"
    make_pdf(path, [None])
    result = extract_pdf_pages(path, use_ocr=False)
    assert result.status == "empty"
    assert result.data.page_count == 1
    assert result.missing_inputs


@pytest.mark.parametrize("filename,content", [
    ("wrong.txt", b"text"), ("fake.pdf", b"not a pdf"),
    ("broken.pdf", b"%PDF-1.7\nbroken"),
])
def test_invalid_files_return_error(tmp_path, filename, content):
    path = tmp_path / filename
    path.write_bytes(content)
    result = extract_pdf_pages(path)
    assert result.status == "error"
    assert result.error
    assert result.data is None


def test_missing_file(tmp_path):
    assert extract_pdf_pages(tmp_path / "missing.pdf").status == "error"


def test_encrypted_file(tmp_path):
    path = tmp_path / "locked.pdf"
    make_pdf(path, ["Private"], password="test-only-password")
    assert extract_pdf_pages(path).status == "error"


def test_size_limit(tmp_path):
    path = tmp_path / "large.pdf"
    with path.open("wb") as output:
        output.write(b"%PDF-1.7")
        output.truncate(20 * 1024 * 1024 + 1)
    result = extract_pdf_pages(path)
    assert result.status == "error"
    assert "20MB" in result.error
