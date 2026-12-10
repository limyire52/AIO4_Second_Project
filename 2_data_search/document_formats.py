"""Local preparation helpers for the existing M1 upload formats."""
from __future__ import annotations

from dataclasses import dataclass
from importlib import import_module
from pathlib import Path
import re
from zipfile import ZipFile


MAX_BYTES = 20 * 1024 * 1024  # Existing M1 upload limit.
MAX_PAGES = 100  # Existing M3 PDF limit.
MAX_XML_BYTES = 8 * 1024 * 1024  # Existing M3 DOCX XML entry limit.
MAX_XML_ARCHIVE_BYTES = 80 * 1024 * 1024
MAX_BLOCKS = 2000  # Existing M3 DOCX logical block limit.
CFB = bytes.fromhex("d0cf11e0a1b11ae1")

WORD_XML = {".docx", ".docm", ".dotx", ".dotm"}
HANCOM = {".hwp", ".hwpx", ".hwpml", ".owpml"}
WORKBOOKS = {".xls", ".xlt", ".xlsx", ".xlsm", ".xltx", ".xltm", ".xlsb", ".ods"}
DELIMITED = {".csv", ".tsv"}
LEGACY = {".doc", ".dot", ".rtf", ".odt", ".svg"}
IMAGES = {
    ".jpg": "JPEG", ".jpeg": "JPEG", ".jpe": "JPEG", ".jfif": "JPEG",
    ".png": "PNG", ".apng": "PNG", ".gif": "GIF", ".webp": "WEBP",
    ".bmp": "BMP", ".dib": "DIB", ".tif": "TIFF", ".tiff": "TIFF",
    ".avif": "AVIF", ".heic": "HEIF", ".heif": "HEIF", ".ico": "ICO",
    ".jp2": "JPEG2000", ".j2k": "JPEG2000", ".jpf": "JPEG2000",
    ".pbm": "PPM", ".pgm": "PPM", ".ppm": "PPM", ".pnm": "PPM",
    ".pcx": "PCX", ".tga": "TGA", ".psd": "PSD",
}


class DocumentError(ValueError):
    """An input or converter failure safe to report without the original document."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Conversion:
    path: Path
    format: str
    version: str | None = None
    notes: tuple[str, ...] = ()
    sheets: tuple[dict, ...] = ()


def library(name, package):
    try:
        return import_module(name)
    except (ImportError, OSError):
        raise DocumentError("decoder_unavailable", f"이 형식에 필요한 {package} 패키지를 불러올 수 없습니다.") from None


def read_prefix(path, size=1024):
    with path.open("rb") as stream:
        return stream.read(size)


def snapshot(source, target):
    if not source.is_file():
        raise DocumentError("unreadable_file", "입력 파일 경로를 확인하세요.")
    with source.open("rb") as input_stream, target.open("xb") as output_stream:
        total = 0
        while chunk := input_stream.read(1024 * 1024):
            total += len(chunk)
            if total > MAX_BYTES:
                raise DocumentError("input_size", "입력 파일은 기존 업로드 한도인 20MB 이하여야 합니다.")
            output_stream.write(chunk)
    if total == 0:
        raise DocumentError("empty_file", "파일이 비어 있습니다.")


def archive(path):
    """Validate an Office ZIP before opening entries. No files are extracted to disk."""
    with ZipFile(path) as package:
        members = package.infolist()
        total = sum(member.file_size for member in members)
        if len(members) > 2000 or total > MAX_XML_ARCHIVE_BYTES:
            raise DocumentError("archive_limit", "문서 패키지의 항목 수 또는 압축 해제 크기가 한도를 넘었습니다.")
        names = {member.filename for member in members}
        if len(names) != len(members):
            raise DocumentError("duplicate_entry", "문서 패키지에 이름이 중복된 항목이 있습니다.")
        if any(member.flag_bits & 1 for member in members):
            raise DocumentError("protected_document", "암호화된 문서 패키지를 읽을 수 없습니다.")
    return names


def read_entry(package, name, limit=MAX_XML_BYTES):
    if package.getinfo(name).file_size > limit:
        raise DocumentError("archive_limit", "문서 내부 항목의 크기가 읽기 한도를 넘었습니다.")
    return package.read(name)


def xml(data):
    return library("defusedxml.ElementTree", "defusedxml").fromstring(
        data, forbid_dtd=True, forbid_entities=True, forbid_external=True,
    )


def localname(tag):
    return tag.rsplit("}", 1)[-1]


def pdf_version(path):
    match = re.search(rb"%PDF-(\d\.\d)", read_prefix(path))
    if not match:
        raise DocumentError("format_mismatch", "PDF 헤더를 찾을 수 없습니다.")
    reader = library("pypdf", "pypdf").PdfReader
    with path.open("rb") as source:
        document = reader(source)
        if document.is_encrypted:
            raise DocumentError("protected_document", "암호화된 PDF입니다. 잠금을 해제한 사본이 필요합니다.")
        count = len(document.pages)
        if not 1 <= count <= MAX_PAGES:
            raise DocumentError("page_limit", "PDF는 기존 분석 범위인 1~100쪽이어야 합니다.")
    return match[1].decode("ascii")


def _read_raster(image, size_limit):
    from PIL import Image, ImageOps

    width, height = image.size
    if width * height > size_limit or max(width, height) > 20_000:
        raise DocumentError("image_limit", "이미지의 가로·세로 크기 또는 전체 픽셀 수가 한도를 넘었습니다.")
    oriented = ImageOps.exif_transpose(image)
    if "A" in oriented.getbands() or "transparency" in oriented.info:
        rgba = oriented.convert("RGBA")
        composite = Image.new("RGB", rgba.size, "white")
        composite.paste(rgba, mask=rgba.getchannel("A"))
        return composite
    return oriented.convert("RGB")


def raster(source, suffix, work):
    image_module = library("PIL.Image", "Pillow")
    expected = IMAGES[suffix]
    if expected == "HEIF":
        container = library("pillow_heif", "pillow-heif").open_heif(source)
        _check_frames(len(container))
        return _raster_output(container, work, expected)
    with image_module.open(source, formats=[expected]) as image:
        return _prepare_raster(image, source, suffix, work, expected)


def _check_frames(count):
    if not 1 <= count <= MAX_PAGES:
        raise DocumentError("page_limit", "이미지는 한 파일에 100프레임 이하만 변환할 수 있습니다.")


def _image_frames(image, start, stop):
    for page in range(start, stop):
        image.seek(page)
        yield image


def _prepare_raster(image, source, suffix, work, expected):
    stop = getattr(image, "n_frames", 1)
    start = int(expected == "PNG" and bool(image.info.get("default_image")))
    _check_frames(stop - start)
    if image.width * image.height > 20_000_000 or max(image.size) > 20_000:
        raise DocumentError("image_limit", "기존 이미지 OCR의 최대 크기를 넘었습니다.")
    if suffix in {".jpg", ".jpeg", ".png"} and stop == 1 and image.getexif().get(274, 1) == 1:
        image.load()
        return Conversion(source, expected)
    return _raster_output(_image_frames(image, start, stop), work, expected)


def _raster_output(images, work, expected):
    frames, budget = [], 60_000_000
    for image in images:
        if expected == "HEIF":
            width, height = image.size
            if width * height > min(budget, 20_000_000) or max(image.size) > 20_000:
                raise DocumentError("image_limit", "HEIF 이미지의 디코딩 크기가 한도를 넘었습니다.")
            image = image.to_pillow()
        frame = _read_raster(image, min(budget, 20_000_000))
        budget -= frame.width * frame.height
        frames.append(frame)
    count = len(frames)
    target = work / ("normalized.png" if count == 1 else "normalized.pdf")
    if count == 1:
        frames[0].save(target, format="PNG")
    else:
        frames[0].save(target, format="PDF", save_all=True, append_images=frames[1:], quality=95)
        pdf_version(target)
    return Conversion(target, expected, notes=("OCR용 이미지 또는 프레임별 PDF로 변환했습니다.",))


def legacy_pdf(source, suffix, work, converter, version=None):
    if converter is None:
        raise DocumentError("converter_required", f"{suffix} 형식은 이 버전을 읽는 로컬 PDF 변환기가 필요합니다.")
    target = work / "normalized.pdf"
    try:
        converter(source, target)
    except Exception:
        raise DocumentError("converter_failed", "등록한 PDF 변환기가 문서를 처리하지 못했습니다.") from None
    if not target.is_file() or target.is_symlink() or target.stat().st_size > MAX_BYTES:
        raise DocumentError("converter_output", "변환기가 분석에 사용할 20MB 이하의 PDF를 만들지 못했습니다.")
    pdf_version(target)
    return Conversion(target, suffix[1:].upper(), version, ("등록한 변환기의 PDF를 기존 분석으로 전달합니다.",))


def convert(source, suffix, work, converter):
    from . import document_office as office

    if suffix == ".pdf":
        return Conversion(source, "PDF", pdf_version(source))
    if suffix in IMAGES:
        return raster(source, suffix, work)
    if suffix in WORD_XML:
        return office.word_xml(source, suffix, work)
    if suffix in HANCOM:
        return office.hancom(source, suffix, work, converter)
    if suffix in WORKBOOKS or suffix in DELIMITED:
        return office.spreadsheet(source, suffix, work)
    if suffix in LEGACY:
        return legacy_pdf(source, suffix, work, converter)
    raise DocumentError("unsupported_extension", "등록되지 않은 파일 형식입니다.")


def publish(conversion, destination):
    suffix = conversion.path.suffix.lower()
    if suffix not in {".pdf", ".docx", ".png", ".jpg", ".jpeg"} or conversion.path.stat().st_size > MAX_BYTES:
        raise DocumentError("output_limit", "변환 결과가 기존 업로드 형식 또는 20MB 한도를 벗어났습니다.")
    return conversion.path.replace(destination.with_suffix(suffix))
