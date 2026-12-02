"""텍스트 PDF를 로컬에서 읽어 페이지별 원문을 반환한다."""

import argparse
import logging
from pathlib import Path
from typing import Literal

from langchain_community.document_loaders import PyPDFLoader
from pydantic import BaseModel, Field
from pypdf.errors import PdfReadError, PyPdfError

from ocr import OcrError, recognize_pdf_page

logger = logging.getLogger(__name__)
MAX_FILE_BYTES = 20 * 1024 * 1024


class PdfInput(BaseModel):
    file_path: Path


class PdfPage(BaseModel):
    page: int = Field(ge=1)
    raw_text: str
    extraction_method: Literal["text", "ocr"] = "text"
    ocr_confidence: float | None = Field(default=None, ge=0, le=1)
    warning: str | None = None
    error: str | None = None


class PdfData(BaseModel):
    filename: str
    page_count: int = Field(ge=0)
    pages: list[PdfPage]


class ExtractionResult(BaseModel):
    status: Literal["success", "empty", "missing_input", "error"]
    data: PdfData | None = None
    # 법령 조회 단계가 아니므로 sources는 비워 둔다.
    sources: list[dict[str, str]] = Field(default_factory=list)
    missing_inputs: list[str] = Field(default_factory=list)
    error: str | None = None


def _check_file(path: Path) -> None:
    if path.suffix.lower() != ".pdf":
        raise ValueError("PDF 파일만 지원합니다.")
    if not path.is_file():
        raise ValueError("PDF 파일을 찾을 수 없습니다.")
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError("20MB 이하의 PDF 파일을 선택해 주세요.")
    with path.open("rb") as stream:
        if b"%PDF-" not in stream.read(1024):
            raise ValueError("PDF 형식을 확인할 수 없습니다.")


def _extract_page(path: Path, number: int, text: str, use_ocr: bool, force_ocr: bool) -> PdfPage:
    if not use_ocr or (text.strip() and not force_ocr):
        return PdfPage(page=number, raw_text=text)
    try:
        result = recognize_pdf_page(path, number)
        return PdfPage(
            page=number, raw_text=result.text, extraction_method="ocr",
            ocr_confidence=result.confidence,
            warning="OCR 인식 결과입니다. 금액·시간·이름은 원본과 대조해 주세요.",
        )
    except OcrError as exc:
        return PdfPage(page=number, raw_text=text, extraction_method="ocr", error=str(exc))


def extract_pdf_pages(
    file_path: str | Path, *, use_ocr: bool = True, force_ocr: bool = False,
) -> ExtractionResult:
    """서버가 확인한 로컬 경로를 받는다. URL이나 file_id는 받지 않는다."""
    try:
        path = PdfInput(file_path=file_path).file_path
        _check_file(path)
        documents = PyPDFLoader(str(path), mode="page").load()
        # 빈 페이지도 남겨 원문 페이지 번호가 어긋나지 않게 한다.
        pages = [
            _extract_page(path, index, document.page_content, use_ocr, force_ocr)
            for index, document in enumerate(documents, start=1)
        ]
        data = PdfData(filename=path.name, page_count=len(pages), pages=pages)
        missing = [f"{page.page}쪽의 텍스트 또는 OCR 결과" for page in pages
                   if not page.raw_text.strip()]
        status = "success" if any(p.raw_text.strip() for p in pages) else "empty"
        if not pages:
            missing.append("내용이 있는 PDF 파일")
        failed = [str(p.page) for p in pages if p.error]
        if failed:
            return ExtractionResult(
                status="error", data=data, missing_inputs=missing,
                error=f"{', '.join(failed)}쪽 OCR에 실패했습니다. 페이지별 error를 확인해 주세요.",
            )
        return ExtractionResult(status=status, data=data, missing_inputs=missing)
    except (ValueError, OSError, PyPdfError) as exc:
        # 원문과 파일 경로는 로그에 남기지 않는다.
        logger.warning("PDF 추출 실패: %s", type(exc).__name__)
        message = str(exc) if isinstance(exc, ValueError) else _read_error(exc)
        return ExtractionResult(status="error", error=message)


def _read_error(exc: Exception) -> str:
    if isinstance(exc, OSError):
        return "파일에 접근할 수 없습니다. 파일 위치와 읽기 권한을 확인해 주세요."
    if isinstance(exc, PdfReadError):
        return "PDF를 읽을 수 없습니다. 손상되거나 암호화된 파일인지 확인해 주세요."
    return "PDF 처리에 실패했습니다. 암호화 여부와 파일 상태를 확인해 주세요."


def main() -> int:
    parser = argparse.ArgumentParser(description="PDF 페이지별 텍스트 추출")
    parser.add_argument("file_path", help="로컬 PDF 파일 경로")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--no-ocr", action="store_true", help="기존 PDF 텍스트만 추출")
    group.add_argument("--force-ocr", action="store_true", help="모든 페이지를 OCR로 읽기")
    args = parser.parse_args()
    result = extract_pdf_pages(args.file_path, use_ocr=not args.no_ocr, force_ocr=args.force_ocr)
    # 원문 출력은 CLI를 실행한 사용자가 요청한 결과에만 한정한다.
    import sys

    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdout.write(result.model_dump_json(indent=2) + "\n")
    return 1 if result.status == "error" else 0


if __name__ == "__main__":
    raise SystemExit(main())
