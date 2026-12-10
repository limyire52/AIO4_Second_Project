"""Turn Office and Hancom contents into plain paragraphs and tables for M3.

본 제품은 한컴의 HWP 문서 파일(.hwp) 공개 문서를 참고하여 개발하였습니다.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from io import StringIO
import json
import os
from pathlib import Path
import re
from struct import unpack_from
import subprocess
import sys
from zipfile import ZipFile, is_zipfile
import zlib

from .document_formats import (
    CFB, MAX_BLOCKS, MAX_XML_ARCHIVE_BYTES, MAX_XML_BYTES, Conversion, DocumentError,
    archive, legacy_pdf, library, localname, read_entry, read_prefix, xml,
)


MAX_CELLS = 40_000
MAX_TEXT = 1_000_000
WORD_MAIN = "application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"
WORD_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
WORD_TAG = "{" + WORD_NS + "}"
PARAGRAPHS = {"p", "para"}
TABLES = {"tbl", "table"}
CELLS = {"tc", "cell"}
ROWS = {"tr", "row"}


@dataclass(frozen=True)
class _PositionedTable:
    rows: list[list[str]]
    merges: list[tuple[int, int, int, int]]


def _clean(text):
    return re.sub(r"[\x00-\x08\x0B\x0C\x0E-\x1F\uFFFE\uFFFF]", "", text)


def _cell_text(value):
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    return _clean(str(value)) if value is not None else ""


def _write_docx(blocks, target):
    document = library("docx", "python-docx").Document()
    units = cells = chars = 0
    for block in blocks:
        if isinstance(block, str):
            text = _clean(block)
            if not text.strip():
                continue
            units += 1
            chars += len(text)
            if units > MAX_BLOCKS or chars > MAX_TEXT:
                raise DocumentError("document_limit", "기존 DOCX 분석에서 읽을 수 있는 문단·본문 크기를 넘었습니다.")
            document.add_paragraph(text)
            continue
        positioned = isinstance(block, _PositionedTable)
        rows = [[_cell_text(item) for item in row] for row in (block.rows if positioned else block)]
        if not rows:
            continue
        columns = max(map(len, rows))
        if not columns:
            continue
        units += len(rows)
        cells += columns * len(rows)
        chars += sum(len(item) for row in rows for item in row)
        if units > MAX_BLOCKS or cells > MAX_CELLS or chars > MAX_TEXT:
            raise DocumentError("document_limit", "기존 DOCX 분석으로 전달할 수 있는 표·본문 크기를 넘었습니다.")
        table = document.add_table(rows=0, cols=columns)
        for row in rows:
            for cell, value in zip(table.add_row().cells, row):
                if value or not positioned:
                    cell.text = value
        if positioned:
            for top, left, bottom, right in block.merges:
                table.rows[top].cells[left].merge(table.rows[bottom].cells[right])
    if not chars:
        raise DocumentError("empty_content", "변환할 문단 또는 표 내용을 찾지 못했습니다.")
    document.save(target)
    archive(target)
    with ZipFile(target) as package:
        read_entry(package, "word/document.xml")


def _xml_text(node, skip_tables=False, *, paragraph_breaks=False):
    name = localname(node.tag).lower()
    if skip_tables and name in TABLES:
        return
    if paragraph_breaks and name in PARAGRAPHS:
        yield "\n"
    if name in {"t", "char"} and node.text:
        yield node.text
    elif name in {"br", "linebreak"}:
        yield "\n"
    elif name == "tab":
        yield "\t"
    for child in node:
        yield from _xml_text(child, skip_tables, paragraph_breaks=paragraph_breaks)
        if name in {"t", "char"} and child.tail:
            yield child.tail


def _nested_tables(node):
    for child in node:
        if localname(child.tag).lower() in TABLES:
            yield child
        else:
            yield from _nested_tables(child)


def _cell_content(cell):
    return "".join(_xml_text(cell, paragraph_breaks=True)).removeprefix("\n")


def _positioned_table(cells):
    locations = []
    try:
        for cell, layout in cells:
            address = layout["celladdr"]
            span = layout.get("cellspan", {})
            row, column = int(address["rowAddr"]), int(address["colAddr"])
            height, width = int(span.get("rowSpan", 1)), int(span.get("colSpan", 1))
            if min(row, column) < 0 or min(height, width) < 1:
                raise ValueError
            locations.append((row, column, row + height - 1, column + width - 1, cell))
    except (KeyError, ValueError):
        raise DocumentError("table_layout", "한글 표의 셀 주소 또는 병합 범위를 확인할 수 없습니다.") from None

    height = max(bottom for _, _, bottom, _, _ in locations) + 1
    width = max(right for _, _, _, right, _ in locations) + 1
    if height > MAX_BLOCKS or height * width > MAX_CELLS:
        raise DocumentError("document_limit", "한글 표의 행·셀 범위가 기존 DOCX 분석 한도를 넘었습니다.")
    rows = [[""] * width for _ in range(height)]
    occupied, merges = set(), []
    for top, left, bottom, right, cell in locations:
        area = {(row, column) for row in range(top, bottom + 1) for column in range(left, right + 1)}
        if occupied.intersection(area):
            raise DocumentError("table_layout", "한글 표의 셀 또는 병합 범위가 서로 겹칩니다.")
        occupied.update(area)
        rows[top][left] = _cell_content(cell)
        if (top, left) != (bottom, right):
            merges.append((top, left, bottom, right))
    return _PositionedTable(rows, merges)


def _table_block(table):
    rows = [[cell for cell in row if localname(cell.tag).lower() in CELLS]
            for row in table if localname(row.tag).lower() in ROWS]
    cells = [(cell, {localname(child.tag).lower(): child.attrib for child in cell
                     if localname(child.tag).lower() in {"celladdr", "cellspan"}})
             for row in rows for cell in row]
    if any(layout for _, layout in cells):
        return _positioned_table(cells)
    return [[_cell_content(cell) for cell in row] for row in rows if row]


def _xml_blocks(node):
    name = localname(node.tag).lower()
    if name in PARAGRAPHS:
        yield "".join(_xml_text(node, skip_tables=True))
        for table in _nested_tables(node):
            yield _table_block(table)
    elif name in TABLES:
        yield _table_block(node)
    else:
        for child in node:
            yield from _xml_blocks(child)


def _require_open_ooxml(source):
    if read_prefix(source, 8) != CFB:
        return
    with library("olefile", "olefile").OleFileIO(source) as container:
        if container.exists("EncryptedPackage"):
            raise DocumentError("protected_document", "암호화된 Office 문서입니다. 잠금을 해제한 사본이 필요합니다.")
    raise DocumentError("format_mismatch", "Office OOXML 압축 패키지와 확장자가 일치하지 않습니다.")


def _native_word_text(node):
    if node.tag in {WORD_TAG + name for name in ("del", "moveFrom", "txbxContent", "instrText")}:
        return ""
    if node.tag == WORD_TAG + "t":
        return node.text or ""
    return "".join(_native_word_text(child) for child in node)


def _native_word_blocks(parent):
    for child in parent:
        if child.tag == WORD_TAG + "p":
            yield _native_word_text(child)
        elif child.tag == WORD_TAG + "tbl":
            for row in child.findall(WORD_TAG + "tr"):
                cells = [" ".join(_native_word_text(p) for p in cell.findall(WORD_TAG + "p"))
                         for cell in row.findall(WORD_TAG + "tc")]
                yield " : ".join(cells)


def _check_native_word_limit(source, body, names):
    # Match the existing M3 reader's nonblank body, header, and footer blocks.
    count = sum(bool(block.strip()) for block in _native_word_blocks(body))
    with ZipFile(source) as package:
        for name in sorted(names):
            if re.fullmatch(r"word/(?:header|footer)\d+\.xml", name):
                part = xml(read_entry(package, name))
                count += sum(bool(block.strip()) for block in _native_word_blocks(part))
    if count > MAX_BLOCKS:
        raise DocumentError("document_limit", "기존 DOCX 분석에서 읽을 수 있는 문단·표 행 수를 넘었습니다.")


def word_xml(source, suffix, work):
    _require_open_ooxml(source)
    names = archive(source)
    if not {"word/document.xml", "[Content_Types].xml"} <= names:
        raise DocumentError("format_mismatch", "Word OOXML 본문과 콘텐츠 형식 목록이 필요합니다.")
    with ZipFile(source) as package:
        document = xml(read_entry(package, "word/document.xml"))
        properties = xml(read_entry(package, "[Content_Types].xml"))
    body = next((child for child in document if localname(child.tag) == "body"), None)
    if localname(document.tag) != "document" or body is None:
        raise DocumentError("format_mismatch", "Word 문서 본문을 찾지 못했습니다.")
    main = next((item.get("ContentType") for item in properties
                 if item.get("PartName") == "/word/document.xml"), None)
    main_types = {
        WORD_MAIN, "application/vnd.ms-word.document.macroEnabled.main+xml",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.template.main+xml",
        "application/vnd.ms-word.template.macroEnabledTemplate.main+xml",
    }
    if main not in main_types:
        raise DocumentError("format_mismatch", "Word 본문의 콘텐츠 형식을 확인할 수 없습니다.")
    version = "Transitional" if document.tag == WORD_TAG + "document" else "Strict/other"
    if suffix == ".docx" and version == "Transitional" and main == WORD_MAIN and "word/vbaProject.bin" not in names:
        _check_native_word_limit(source, body, names)
        return Conversion(source, "DOCX", version)
    target = work / "normalized.docx"
    _write_docx(_xml_blocks(body), target)
    return Conversion(target, "Word OOXML", version, (
        "본문과 표의 텍스트를 DOCX로 재구성했습니다. 매크로·그림·서식은 전달하지 않습니다.",
    ))


def _hwpx_blocks(source):
    names = archive(source)
    sections = sorted((int(match[1]), name) for name in names
                      if (match := re.fullmatch(r"Contents/section(\d+)\.xml", name)))
    with ZipFile(source) as package:
        if "META-INF/manifest.xml" in names:
            manifest = xml(read_entry(package, "META-INF/manifest.xml"))
            if any(localname(node.tag) == "encryption-data" for node in manifest.iter()):
                raise DocumentError("protected_document", "암호화된 HWPX 본문을 읽을 수 없습니다.")
        if not sections:
            raise DocumentError("format_mismatch", "HWPX 본문의 Contents/section*.xml을 찾지 못했습니다.")
        for _, name in sections:
            section = xml(read_entry(package, name))
            if localname(section.tag).lower() not in {"sec", "section"}:
                raise DocumentError("format_mismatch", "HWPX 구역 본문 서식을 확인할 수 없습니다.")
            yield from _xml_blocks(section)


_HWP_INLINE_OR_EXTENDED = set(range(1, 10)) | set(range(11, 13)) | set(range(14, 24))
_HWP_SHORT_TEXT = {9: "\t", 10: "\n", 24: "-", 30: " ", 31: " "}


def _hwp_paragraph(payload):
    if len(payload) % 2:
        raise DocumentError("bad_hwp_record", "HWP 본문의 문자 레코드가 손상되었습니다.")
    text = bytearray()
    offset = 0
    while offset < len(payload):
        char = unpack_from("<H", payload, offset)[0]
        if char >= 32:
            text.extend(payload[offset:offset + 2])
        elif char in _HWP_SHORT_TEXT:
            text.extend(_HWP_SHORT_TEXT[char].encode("utf-16le"))
        offset += 16 if char in _HWP_INLINE_OR_EXTENDED else 2
    if offset != len(payload):
        raise DocumentError("bad_hwp_record", "HWP 본문의 문자 제어 레코드가 손상되었습니다.")
    return text.decode("utf-16le")


def _hwp_records(data):
    offset = 0
    while offset < len(data):
        if len(data) - offset < 4:
            raise DocumentError("bad_hwp_record", "HWP 본문 레코드 헤더가 손상되었습니다.")
        record = unpack_from("<I", data, offset)[0]
        size = record >> 20
        offset += 4
        if size == 0xFFF:
            if len(data) - offset < 4:
                raise DocumentError("bad_hwp_record", "HWP 확장 레코드 크기를 확인할 수 없습니다.")
            size = unpack_from("<I", data, offset)[0]
            offset += 4
        if size > len(data) - offset:
            raise DocumentError("bad_hwp_record", "HWP 본문 레코드가 선언한 길이만큼 존재하지 않습니다.")
        if record & 0x3FF == 67:  # HWPTAG_PARA_TEXT
            yield _hwp_paragraph(data[offset:offset + size])
        offset += size


def _hwp_body(container, sections, compressed):
    budget = MAX_XML_ARCHIVE_BYTES
    for _, path in sections:
        if container.get_size(path) > budget:
            raise DocumentError("archive_limit", "HWP 본문 크기가 읽기 한도를 넘었습니다.")
        with container.openstream(path) as stream:
            data = stream.read()
        if compressed:
            inflater = zlib.decompressobj(-15)
            data = inflater.decompress(data, budget + 1)
            if len(data) > budget or not inflater.eof:
                raise DocumentError("archive_limit", "HWP 본문 압축을 안전하게 해제할 수 없습니다.")
        budget -= len(data)
        yield from _hwp_records(data)


def _hwp5(source, target):
    with library("olefile", "olefile").OleFileIO(source) as container:
        if not container.exists("FileHeader") or container.get_size("FileHeader") > 256:
            raise DocumentError("format_mismatch", "HWP 파일 헤더를 찾을 수 없습니다.")
        with container.openstream("FileHeader") as stream:
            header = stream.read()
        if len(header) < 40 or not header.startswith(b"HWP Document File"):
            raise DocumentError("format_mismatch", "HWP 파일 헤더와 확장자가 일치하지 않습니다.")
        version = ".".join(map(str, reversed(header[32:36])))
        if not version.startswith("5."):
            raise DocumentError("unsupported_version", f"이 OLE HWP 버전({version})의 변환기가 필요합니다.")
        flags = unpack_from("<I", header, 36)[0]
        if flags & (0x2 | 0x4 | 0x10 | 0x100 | 0x400):
            raise DocumentError("protected_document", "암호·배포용 또는 DRM 보호 HWP입니다.")
        sections = sorted((int(match[1]), path) for path in container.listdir()
                          if len(path) == 2 and path[0] == "BodyText"
                          and (match := re.fullmatch(r"Section(\d+)", path[1])))
        _write_docx(_hwp_body(container, sections, flags & 1), target)
    return version


def hancom(source, suffix, work, converter):
    target = work / "normalized.docx"
    if is_zipfile(source):
        _write_docx(_hwpx_blocks(source), target)
        return Conversion(target, "HWPX", notes=("OWPML 구역의 문단과 표를 DOCX로 재구성했습니다.",))
    if read_prefix(source, 8) == CFB and suffix == ".hwp":
        version = _hwp5(source, target)
        return Conversion(target, "HWP", version, ("HWP 본문 문자를 추출했습니다. 원본 표 배치와 삽입 이미지는 보존되지 않습니다.",))
    if suffix in {".hwpml", ".owpml"}:
        if source.stat().st_size > MAX_XML_BYTES:
            raise DocumentError("archive_limit", "한글 XML 문서의 크기가 읽기 한도를 넘었습니다.")
        document = xml(source.read_bytes())
        if localname(document.tag).lower() not in {"hwpml", "hwp", "owpml"}:
            raise DocumentError("format_mismatch", "한글 XML 본문 형식을 확인할 수 없습니다.")
        _write_docx(_xml_blocks(document), target)
        return Conversion(target, "HWP XML", notes=("한글 XML의 문단과 표를 DOCX로 재구성했습니다.",))
    signature = re.match(rb"HWP Document File V(\d\.\d{1,2})", read_prefix(source, 40))
    if suffix == ".hwp" and signature:
        return legacy_pdf(source, suffix, work, converter, signature[1].decode("ascii"))
    raise DocumentError("format_mismatch", "HWP/HWPX의 알려진 문서 구조를 확인할 수 없습니다.")


def _workbook_structure(source, suffix):
    if suffix in {".xls", ".xlt"}:
        prefix = read_prefix(source, 8)
        if prefix != CFB and prefix[:2] not in {b"\x09\x00", b"\x09\x02", b"\x09\x04", b"\x09\x08"}:
            raise DocumentError("format_mismatch", "이전 Excel 통합 문서 헤더를 확인할 수 없습니다.")
        if prefix == CFB:
            with library("olefile", "olefile").OleFileIO(source) as container:
                if not (container.exists("Workbook") or container.exists("Book")):
                    raise DocumentError("format_mismatch", "이전 Excel 통합 문서 스트림을 찾을 수 없습니다.")
        return "Excel BIFF"
    if suffix != ".ods":
        _require_open_ooxml(source)
    names = archive(source)
    expected = "content.xml" if suffix == ".ods" else "xl/workbook.bin" if suffix == ".xlsb" else "xl/workbook.xml"
    if expected not in names:
        raise DocumentError("format_mismatch", "스프레드시트 패키지의 통합 문서가 확장자와 일치하지 않습니다.")
    if suffix == ".ods":
        with ZipFile(source) as package:
            if "mimetype" not in names or read_entry(package, "mimetype", 256).strip() != b"application/vnd.oasis.opendocument.spreadsheet":
                raise DocumentError("format_mismatch", "ODS 스프레드시트 MIME을 확인할 수 없습니다.")
    if expected == "xl/workbook.xml":
        _check_ooxml_sheet_limits(source, names)
    return "ODS" if suffix == ".ods" else "Excel BIFF12" if suffix == ".xlsb" else "Excel OOXML"


def _check_ooxml_sheet_limits(source, names):
    """Reject huge sparse coordinates before the native reader builds its cell range."""
    rows = cells = 0
    with ZipFile(source) as package:
        for name in sorted(names):
            if not re.fullmatch(r"xl/worksheets/[^/]+\.xml", name):
                continue
            worksheet = xml(read_entry(package, name))
            error_cell = next((cell for cell in worksheet.iter()
                               if localname(cell.tag) == "c" and cell.get("t") == "e"), None)
            if error_cell is not None:
                address = error_cell.get("r", "")
                location = f" ({address})" if re.fullmatch(r"[A-Z]{1,3}[1-9]\d{0,6}", address) else ""
                raise DocumentError("workbook_cell_error", f"Excel 오류 셀{location}을 확인한 뒤 다시 준비하세요.")
            dimension = _sheet_rectangle(worksheet)
            if dimension is not None:
                height, width = dimension
                rows += height + 1
                cells += height * width
            if rows > MAX_BLOCKS or cells > MAX_CELLS:
                raise DocumentError("document_limit", "스프레드시트의 사용 행·셀 범위가 기존 DOCX 분석 한도를 넘었습니다.")


def _sheet_rectangle(worksheet):
    first_row, last_row, first_column, last_column = 1_048_577, 0, 16_385, 0
    for cell in worksheet.iter():
        if localname(cell.tag) != "c" or not any(localname(child.tag) in {"v", "is", "f"} for child in cell):
            continue
        if match := re.fullmatch(r"([A-Z]{1,3})([1-9]\d{0,6})", cell.get("r", "")):
            column = 0
            for letter in match[1]:
                column = column * 26 + ord(letter) - ord("A") + 1
            row = int(match[2])
            first_row, last_row = min(first_row, row), max(last_row, row)
            first_column, last_column = min(first_column, column), max(last_column, column)
    return (last_row - first_row + 1, last_column - first_column + 1) if last_row else None


def _workbook_blocks(source, sheets):
    calamine = library("python_calamine", "python-calamine")
    with source.open("rb") as stream:
        try:
            book = calamine.CalamineWorkbook.from_filelike(stream)
        except calamine.PasswordError:
            raise DocumentError("protected_document", "암호화된 스프레드시트를 읽을 수 없습니다.") from None
        with book:
            yield from _sheet_blocks(book, sheets)


def _sheet_blocks(book, sheets):
    total_size = total_rows = 0
    if len(book.sheet_names) >= MAX_BLOCKS:
        raise DocumentError("document_limit", "시트 수가 기존 DOCX 분석의 범위를 넘었습니다.")
    for name in book.sheet_names:
        sheet = book.get_sheet_by_name(name)
        if not sheet.height or not sheet.width:
            continue
        total_size += sheet.height * sheet.width
        total_rows += sheet.height + 1
        if total_size > MAX_CELLS or total_rows > MAX_BLOCKS:
            raise DocumentError("document_limit", "통합 문서의 행·셀 수가 기존 DOCX 분석 범위를 넘었습니다.")
        start = tuple(sheet.start) if sheet.start is not None else (0, 0)
        sheets.append({"name": name, "first_row": start[0] + 1, "first_column": start[1] + 1,
                       "rows": sheet.height, "columns": sheet.width})
        yield f"시트 {name} (원본 {start[0] + 1}행, {start[1] + 1}열부터)"
        yield sheet.to_python()


def _delimited(source, suffix):
    data = source.read_bytes()
    encoding = "utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    try:
        text = data.decode(encoding)
    except UnicodeDecodeError:
        if encoding == "utf-16":
            raise
        encoding, text = "cp949", data.decode("cp949")
    if "\x00" in text:
        raise DocumentError("format_mismatch", "CSV/TSV의 텍스트 인코딩을 확인할 수 없습니다.")
    delimiter = "\t" if suffix == ".tsv" else ","
    rows, count = [], 0
    for row in csv.reader(StringIO(text, newline=""), delimiter=delimiter, strict=True):
        rows.append(row)
        count += len(row)
        if len(rows) > MAX_BLOCKS or count > MAX_CELLS:
            raise DocumentError("document_limit", "CSV/TSV 행·셀 수가 기존 DOCX 분석 범위를 넘었습니다.")
    return rows, encoding


def spreadsheet(source, suffix, work):
    target = work / "normalized.docx"
    if suffix in {".csv", ".tsv"}:
        rows, version = _delimited(source, suffix)
        _write_docx((rows,), target)
        return Conversion(target, suffix[1:].upper(), version, ("텍스트와 열 순서를 DOCX 표로 옮겼습니다.",))
    version = _workbook_structure(source, suffix)
    sheets = _convert_workbook_separately(source, target, work / "workbook-result.json")
    return Conversion(target, version, notes=(
        "시트별 셀 값을 DOCX 표로 옮겼습니다. 수식을 다시 계산하지 않으며 매크로·표시 서식은 전달하지 않습니다.",
    ), sheets=tuple(sheets))


def _convert_workbook_separately(source, target, receipt):
    # Keep native decoder crashes out of the caller and preserve the caller's installed libraries.
    paths = [str(Path(item).resolve()) for item in sys.path if item]
    environment = {**os.environ, "PYTHONPATH": os.pathsep.join(dict.fromkeys(paths))}
    options = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    try:
        subprocess.run(
            [sys.executable, "-B", "-m", "2_data_search.document_office", str(source), str(target), str(receipt)],
            cwd=Path(__file__).resolve().parents[1], env=environment, timeout=45, check=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **options,
        )
        result = json.loads(receipt.read_text(encoding="utf-8"))
    except subprocess.TimeoutExpired:
        raise DocumentError("conversion_timeout", "스프레드시트 변환이 제한 시간 안에 끝나지 않았습니다.") from None
    except (OSError, ValueError, subprocess.CalledProcessError):
        raise DocumentError("conversion_failed", "스프레드시트 변환 작업을 완료하지 못했습니다.") from None
    if "error" in result:
        raise DocumentError(result["code"], result["error"])
    return result["sheets"]


def _workbook_worker(source, target, receipt):
    sheets = []
    try:
        _write_docx(_workbook_blocks(source, sheets), target)
        result = {"sheets": sheets}
    except DocumentError as error:
        result = {"code": error.code, "error": str(error)}
    Path(receipt).write_text(json.dumps(result, ensure_ascii=True), encoding="utf-8")


if __name__ == "__main__":
    _workbook_worker(*map(Path, sys.argv[1:]))
