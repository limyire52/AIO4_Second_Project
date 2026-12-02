"""PDF 페이지를 이미지로 렌더링하고 한국어 OCR을 로컬에서 실행한다."""

from functools import lru_cache
from contextlib import closing
from pathlib import Path

from pydantic import BaseModel, Field

MODEL_DIR = Path(__file__).resolve().parent / ".ocr_models"


class OcrResult(BaseModel):
    text: str
    confidence: float | None = Field(default=None, ge=0, le=1)


class OcrError(RuntimeError):
    """문서 내용이나 경로를 포함하지 않는 사용자용 OCR 오류."""


@lru_cache(maxsize=1)
def _get_engine():
    from rapidocr import LangRec, ModelType, OCRVersion, RapidOCR

    return RapidOCR(params={
        "Global.model_root_dir": str(MODEL_DIR),
        "Global.log_level": "critical",
        # 방향 분류기가 한국어·숫자 줄을 뒤집는 사례가 있어 정방향 문서로 처리한다.
        "Global.use_cls": False,
        "Det.ocr_version": OCRVersion.PPOCRV5,
        "Det.model_type": ModelType.MOBILE,
        "Det.mean": [0.485, 0.456, 0.406],
        "Det.std": [0.229, 0.224, 0.225],
        "Rec.lang_type": LangRec.KOREAN,
        "Rec.ocr_version": OCRVersion.PPOCRV5,
        "Rec.model_type": ModelType.MOBILE,
        "EngineConfig.onnxruntime.intra_op_num_threads": 2,
        "EngineConfig.onnxruntime.inter_op_num_threads": 2,
    })


def _render_page(file_path: Path, page_number: int):
    import pypdfium2 as pdfium

    # 한 번에 한 페이지만 처리하고 큰 페이지의 메모리 사용을 제한한다.
    with pdfium.PdfDocument(str(file_path)) as pdf:
        with closing(pdf[page_number - 1]) as page:
            width, height = page.get_size()
            scale = min(200 / 72, 3000 / max(width, height))
            with closing(page.render(scale=scale)) as bitmap:
                return bitmap.to_pil().convert("RGB").copy()


def recognize_pdf_page(file_path: Path, page_number: int) -> OcrResult:
    """1부터 시작하는 페이지 번호를 받는다. 이미지·원문은 저장하지 않는다."""
    try:
        engine = _get_engine()
        with _render_page(file_path, page_number) as image:
            result = engine(image)
        texts = result.txts
        if texts is None or len(texts) == 0:
            return OcrResult(text="")
        scores = result.scores
        confidence = float(sum(scores) / len(scores)) if scores is not None and len(scores) else None
        return OcrResult(text="\n".join(texts), confidence=confidence)
    except Exception as exc:
        # 외부 라이브러리의 다운로드·추론 오류도 공통 응답으로 변환한다.
        raise OcrError(
            "OCR 실행에 실패했습니다. OCR 패키지 설치와 최초 모델 다운로드 연결을 확인해 주세요."
        ) from exc
