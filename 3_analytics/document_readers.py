"""이미지·DOCX 읽기와 기본 RapidOCR. 문서 외부 전송 없음."""
import warnings
import zipfile
import re
from pathlib import Path
from xml.etree import ElementTree as ET
from PIL import Image
from contextlib import closing
from functools import lru_cache
import os

# ── 형식 검사·DOCX 본문과 표 ──
MAX_IMAGE_PIXELS = 20_000_000
MAX_ZIP_BYTES = 80 * 1024 * 1024
MAX_XML_BYTES = 8 * 1024 * 1024
MAX_DOCX_BLOCKS = 2000
W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"


def read_text_document(path):
    """Shared extraction/preview dispatch for non-paginated office documents."""
    if path.suffix.lower() == '.docx':
        return read_docx(path)
    from importlib import import_module
    texts, methods, failures, locations, _ = import_module('3_analytics.office_readers').read_office(path)
    return texts, methods, failures, locations


def validate_image(path: Path):
    with warnings.catch_warnings():
        warnings.simplefilter("error", Image.DecompressionBombWarning)
        with Image.open(path) as image:
            expected = "PNG" if path.suffix.lower() == ".png" else "JPEG"
            if image.format != expected:
                raise ValueError("이미지 확장자와 실제 파일 형식이 다릅니다.")
            if image.width * image.height > MAX_IMAGE_PIXELS or max(image.size) > 20000:
                raise ValueError("이미지는 2천만 화소·한 변 20000픽셀 이하만 지원합니다.")
            if getattr(image, "n_frames", 1) != 1:
                raise ValueError("여러 프레임의 이미지는 지원하지 않습니다.")
            image.verify()


def _open_docx(path):
    archive = zipfile.ZipFile(path)
    try:
        infos = archive.infolist()
        names = [i.filename for i in infos]
        if len(infos) > 2000 or len(names) != len(set(names)):
            raise ValueError("DOCX 내부 파일 수 또는 중복 항목을 확인하세요.")
        if sum(i.file_size for i in infos) > MAX_ZIP_BYTES:
            raise ValueError("DOCX 압축 해제 크기는 80MB 이하여야 합니다.")
        if any(i.flag_bits & 1 for i in infos) or "word/vbaProject.bin" in names:
            raise ValueError("암호화·매크로가 없는 DOCX를 사용하세요.")
        if not {"[Content_Types].xml", "word/document.xml"} <= set(names):
            raise ValueError("Word DOCX 문서 구조가 아닙니다.")
        content = _xml(archive, "[Content_Types].xml")
        valid = any(n.attrib.get("PartName") == "/word/document.xml" and n.attrib.get("ContentType") ==
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml" for n in content)
        if not valid:
            raise ValueError("일반 DOCX 본문 형식이 아닙니다.")
        return archive
    except Exception:
        archive.close()
        raise


def _xml(archive, name):
    if archive.getinfo(name).file_size > MAX_XML_BYTES:
        raise ValueError("DOCX XML 한 개의 크기는 8MB 이하여야 합니다.")
    data = archive.read(name)
    declarations = data.replace(b"\x00", b"").upper()
    if b"<!DOCTYPE" in declarations or b"<!ENTITY" in declarations:
        raise ValueError("외부 선언이 없는 DOCX XML만 지원합니다.")
    return ET.fromstring(data)


def validate_docx(path):
    with _open_docx(path) as archive:
        if _xml(archive, "word/document.xml").find(W + "body") is None:
            raise ValueError("DOCX 본문이 없습니다.")


def _paragraph_text(node):
    if node.tag in {W+"del", W+"moveFrom", W+"txbxContent", W+"instrText"}:
        return ""  # 삭제된 변경 추적 내용·필드 코드·텍스트 상자는 본문으로 간주하지 않는다.
    if node.tag == W+"t":
        return node.text or ""
    if node.tag in {W+"tab", W+"br", W+"cr"}:
        return " "
    return "".join(_paragraph_text(child) for child in node)


def read_docx(path):
    texts, locations, failures = [], [], []

    def append(text, **position):
        if text.strip():
            if len(texts) >= MAX_DOCX_BLOCKS:
                raise ValueError("DOCX 문단·표 행은 2000개 이하만 지원합니다.")
            texts.append(text.strip())
            locations.append(dict(page=len(texts), physical_page=None, **position))

    with _open_docx(path) as archive:
        parts = [("word/document.xml", "body")]
        parts += [(name, "header" if "/header" in name else "footer") for name in sorted(archive.namelist())
                  if re.fullmatch(r"word/(?:header|footer)\d+\.xml", name)]
        for name, scope in parts:
            tree = _xml(archive, name)
            parent = tree.find(W+"body") if scope == "body" else tree
            if parent is None:
                raise ValueError("DOCX 본문이 없습니다.")
            if any(n.tag in {W+"drawing", W+"pict", W+"object", W+"txbxContent", W+"altChunk", W+"sdt"} for n in parent.iter()):
                failures.append("DOCX 삽입 이미지·도형·텍스트 상자·특수 콘텐츠는 원본 대조 또는 PDF 변환이 필요합니다.")
            paragraph, table = 0, 0
            for child in parent:
                if child.tag == W+"p":
                    paragraph += 1
                    append(_paragraph_text(child), kind="paragraph", part=name, paragraph=paragraph)
                elif child.tag == W+"tbl":
                    table += 1
                    for row, tr in enumerate(child.findall(W+"tr"), 1):
                        if tr.find(".//"+W+"tbl") is not None:
                            failures.append("DOCX 중첩 표는 원본 확인이 필요합니다.")
                        cells = [" ".join(_paragraph_text(p) for p in tc.findall(W+"p")) for tc in tr.findall(W+"tc")]
                        merged=any(tc.find('.//'+W+'gridSpan') is not None or tc.find('.//'+W+'vMerge') is not None for tc in tr.findall(W+'tc'))
                        append(" : ".join(cells), kind="table_row", part=name, table=table, row=row,
                               column_count=len(cells),merged_cells=merged)
        if any(n.startswith(("word/footnotes", "word/endnotes")) for n in archive.namelist()):
            failures.append("DOCX 각주·미주는 별도 원본 확인이 필요합니다.")
    if not texts:
        texts, locations = [""], [dict(page=1, physical_page=None, kind="empty_document", part="word/document.xml")]
    return texts, ["text"]*len(texts), list(dict.fromkeys(failures)), locations

# ── 기본 PDF·이미지 OCR ──
@lru_cache(maxsize=1)
def _engine():
    root = Path(os.environ.get("M3_RAPIDOCR_MODEL_DIR",str(Path(__file__).parent / ".ocr_models")))
    if not all((root/name).is_file() for name in ('ch_PP-OCRv5_det_mobile.onnx','korean_PP-OCRv5_rec_mobile.onnx')):
        raise ValueError('로컬 OCR 모델이 없습니다. 모델 다운로드 전에 사용자 승인이 필요합니다.')
    from rapidocr import LangRec, ModelType, OCRVersion, RapidOCR

    return RapidOCR(params={
        "Global.model_root_dir": str(root),
        "Global.log_level": "critical",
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


class OCRText(str):
    """기존 문자열 반환과 호환하며 요청 내부에서만 좌표·점수를 전달한다."""
    def __new__(cls, text, tokens, image_size):
        value = super().__new__(cls, text)
        value.ocr_tokens, value.image_size = tokens, image_size
        return value


def _recognize_with_positions(image):
    import math
    result = _engine()(image)
    texts = list(result.txts) if result.txts is not None else []
    boxes, scores = getattr(result, 'boxes', None), getattr(result, 'scores', None)
    tokens = []
    for index, text in enumerate(texts):
        try:
            points = [[float(x), float(y)] for x, y in boxes[index]]
            if len(points) != 4 or not all(math.isfinite(v) for point in points for v in point):
                continue
            if max(p[0] for p in points) <= min(p[0] for p in points) or max(p[1] for p in points) <= min(p[1] for p in points):
                continue
            score = float(scores[index]) if scores is not None and index < len(scores) else None
            if score is not None and (not math.isfinite(score) or not 0 <= score <= 1):
                score = None
            tokens.append({'id': index, 'text': str(text), 'box': points, 'confidence': score})
        except (TypeError, ValueError, IndexError):
            continue  # 좌표가 없는 결과도 기존 텍스트 추출은 유지한다.
    return OCRText('\n'.join(texts), tokens, list(image.size))


def recognize_page(path: Path, number: int) -> str:
    import pypdfium2 as pdfium

    with pdfium.PdfDocument(str(path)) as pdf:
        with closing(pdf[number - 1]) as page:
            scale = min(200 / 72, 3000 / max(page.get_size()))
            with closing(page.render(scale=scale)) as bitmap:
                with bitmap.to_pil().convert("RGB") as image:
                    return _recognize_with_positions(image)


def recognize_image(path: Path) -> str:
    from PIL import Image, ImageOps

    with Image.open(path) as source:
        with ImageOps.exif_transpose(source) as oriented:
            with oriented.convert("RGBA") as rgba:
                with Image.new("RGB", rgba.size, "white") as background:
                    background.paste(rgba, mask=rgba.getchannel("A"))
                    background.thumbnail((3000, 3000), Image.Resampling.LANCZOS)
                    return _recognize_with_positions(background)


def render_review_pages(path,pages):
    """전송 검토용 로컬 RGB 렌더. 메타데이터·원본 PDF 바이트는 포함하지 않는다."""
    import pypdfium2 as pdfium
    from PIL import ImageOps
    if path.suffix.lower()=='.pdf':
        with pdfium.PdfDocument(str(path)) as pdf:
            if any(type(n) is not int or not 1<=n<=len(pdf) for n in pages):raise ValueError('검토 쪽 번호 오류')
            for number in pages:
                with closing(pdf[number-1]) as page:
                    scale=min(200/72,3000/max(page.get_size()))
                    with closing(page.render(scale=scale)) as bitmap:
                        with bitmap.to_pil() as image:yield number,image.convert('RGB')
    else:
        if pages!=[1]:raise ValueError('이미지는 1쪽만 지원합니다.')
        with Image.open(path) as source:
            with ImageOps.exif_transpose(source) as oriented:
                image=Image.new('RGB',oriented.size,'white')
                with oriented.convert('RGBA') as rgba:image.paste(rgba,mask=rgba.getchannel('A'))
                image.thumbnail((3000,3000),Image.Resampling.LANCZOS)
                yield 1,image
