"""Bounded local XLSX/HWPX/HWP readers. Never execute formulas, macros or links."""
from __future__ import annotations

from datetime import datetime, timedelta
from importlib import import_module
from decimal import Decimal
from pathlib import Path, PurePosixPath
import posixpath
import re
import struct
import zipfile
import zlib
from xml.etree import ElementTree as ET

header_role = import_module('3_analytics.roster_headers').header_role

MAX_BYTES = 80 * 1024 * 1024
MAX_XML = 8 * 1024 * 1024
MAX_ROWS = 2000
MAX_CELLS = 50000
S = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


def archive(path):
    value = zipfile.ZipFile(path)
    try:
        infos = value.infolist()
        names = [i.filename for i in infos]
        if (len(infos) > 2000 or len(set(names)) != len(names)
                or sum(i.file_size for i in infos) > MAX_BYTES
                or any(i.flag_bits & 1 or '..' in PurePosixPath(i.filename).parts
                       or i.filename.startswith(('/', '\\')) for i in infos)):
            raise ValueError("문서 압축 구조·암호화·크기 제한을 확인하세요.")
        if any('vba' in n.lower() or 'macros' in n.lower() for n in names):
            raise ValueError("매크로 문서는 지원하지 않습니다.")
        return value
    except Exception:
        value.close()
        raise


def xml(value, name):
    if value.getinfo(name).file_size > MAX_XML:
        raise ValueError("문서 XML은 항목당 8MB 이하여야 합니다.")
    data = value.read(name)
    declaration = data.replace(b'\0', b'').upper()
    if b'<!DOCTYPE' in declaration or b'<!ENTITY' in declaration:
        raise ValueError("외부 선언이 포함된 문서는 지원하지 않습니다.")
    return ET.fromstring(data)


def _text(node):
    return ''.join(n.text or '' for n in node.iter() if n.tag.rsplit('}', 1)[-1] == 't')


def _column(reference):
    if not re.fullmatch(r'[A-Z]{1,3}[1-9]\d{0,6}', reference):
        raise ValueError("잘못된 엑셀 셀 주소입니다.")
    number = 0
    for char in re.match(r'[A-Z]+', reference)[0]:
        number = number * 26 + ord(char) - 64
    if number > 256:
        raise ValueError("분석 대상 엑셀은 256열 이하여야 합니다.")
    return number


def read_workbook(path):
    """Typed rows, with original cell references; cached formulas are never trusted."""
    result, count = [], 0
    with archive(path) as value:
        workbook = xml(value, 'xl/workbook.xml')
        if workbook.find(S+'workbookProtection') is not None:
            raise ValueError("보호를 해제한 엑셀을 사용하세요.")
        if any(n.startswith('xl/externalLinks/') for n in value.namelist()):
            raise ValueError("외부 연결이 없는 엑셀을 사용하세요.")
        rels = {n.get('Id'): n for n in xml(value, 'xl/_rels/workbook.xml.rels')}
        strings = [_text(n) for n in xml(value, 'xl/sharedStrings.xml')] if 'xl/sharedStrings.xml' in value.namelist() else []
        styles, custom = [], {}
        if 'xl/styles.xml' in value.namelist():
            tree = xml(value, 'xl/styles.xml')
            custom = {int(n.get('numFmtId')): n.get('formatCode', '') for n in tree.findall('.//'+S+'numFmt')}
            styles = [int(n.get('numFmtId', '0')) for n in tree.findall('./'+S+'cellXfs/'+S+'xf')]
        props = workbook.find(S+'workbookPr')
        epoch1904 = props is not None and props.get('date1904') in ('1', 'true')
        for sheet in workbook.findall('./'+S+'sheets/'+S+'sheet'):
            if sheet.get('state', 'visible') != 'visible':
                continue
            rel = rels[sheet.get(R+'id')]
            if rel.get('TargetMode') == 'External':
                raise ValueError("외부 시트는 지원하지 않습니다.")
            target = rel.get('Target', '')
            part = target.lstrip('/') if target.startswith('/') else posixpath.normpath('xl/'+target)
            if not part.startswith('xl/worksheets/'):
                raise ValueError("엑셀 시트 경로를 확인하세요.")
            tree = xml(value, part)
            if tree.find(S+'sheetProtection') is not None:
                raise ValueError("보호된 시트는 지원하지 않습니다.")
            rows = []
            for row in tree.findall('./'+S+'sheetData/'+S+'row'):
                cells = {}
                for cell in row.findall(S+'c'):
                    count += 1
                    if count > MAX_CELLS:
                        raise ValueError("엑셀은 전체 50000셀 이하만 지원합니다.")
                    ref, kind = cell.get('r', ''), cell.get('t', 'n')
                    col = _column(ref)
                    cached = cell.find(S+'v')
                    raw = cached.text if cached is not None and cached.text else ''
                    formula = cell.find(S+'f') is not None
                    val = raw
                    if kind == 's':
                        index = int(raw)
                        if index < 0 or index >= len(strings):
                            raise ValueError("공유 문자열 인덱스를 확인하세요.")
                        val = strings[index]
                    elif kind == 'inlineStr':
                        val = _text(cell)
                    elif kind == 'n' and raw:
                        val = Decimal(raw)
                        if not val.is_finite():
                            raise ValueError("유한한 셀 값만 지원합니다.")
                        style = int(cell.get('s', '0'))
                        fmt = styles[style] if style < len(styles) else 0
                        code = custom.get(fmt, '').lower()
                        code = re.sub(r'"[^"]*"|\\.', '', code)
                        if fmt in {14, 15, 16, 17, 22} or ('y' in code and 'd' in code):
                            base = datetime(1904, 1, 1) if epoch1904 else datetime(1899, 12, 30)
                            if not 0 <= val <= 2950000:
                                raise ValueError("엑셀 날짜 범위를 확인하세요.")
                            val = (base + timedelta(days=float(val))).date().isoformat()
                        elif fmt in {18, 19, 20, 21, 45, 46, 47} or ('h' in code and 'm' in code):
                            minutes = int((val % 1) * 1440 + Decimal('0.5')) % 1440
                            val = f'{minutes//60:02d}:{minutes%60:02d}'
                    if kind in ('e', 'b'):
                        val = '[셀 오류]' if kind == 'e' else raw
                    if len(str(val)) > 20000:
                        raise ValueError('셀 텍스트는 20000자 이하여야 합니다.')
                    cells[col] = dict(value=val, formula=formula, ref=ref)
                if cells:
                    rows.append(dict(row=int(row.get('r', len(rows)+1)), cells=cells))
                    if sum(len(s['rows']) for s in result)+len(rows) > MAX_ROWS:
                        raise ValueError("엑셀은 전체 2000행 이하만 지원합니다.")
            result.append(dict(name=sheet.get('name', ''), part=part, rows=rows,
                               merged=tree.find(S+'mergeCells') is not None))
    if not result:
        raise ValueError("읽을 수 있는 시트가 없습니다.")
    return result


def worker_names(sheets):
    names = set()
    for sheet in sheets:
        if sheet.get('notes_only'): continue
        name_col = None
        for row in sheet['rows']:
            for col, cell in row['cells'].items():
                if header_role(cell['value']) == 'name':
                    name_col = col
                    break
            else:
                if name_col in row['cells']:
                    name = str(row['cells'][name_col]['value']).strip()
                    if name and not row['cells'][name_col].get('formula') and len(name) <= 100 and name not in ('합계', '총계'):
                        names.add(name)
    return names


def read_xlsx(path):
    sheets = read_workbook(path)
    names = worker_names(sheets)
    texts, locations, warnings = [], [], []
    for sheet in sheets:
        for row in sheet['rows']:
            cells = row['cells']
            rendered = []
            for col in range(1, max(cells)+1):
                cell = cells.get(col, {})
                val = '[수식 셀: 원본 확인]' if cell.get('formula') else str(cell.get('value', ''))
                for name in sorted(names, key=len, reverse=True):
                    val = val.replace(name, '[이름]')
                rendered.append(val)
            texts.append(' : '.join(rendered))
            locations.append(dict(page=len(texts), physical_page=None, kind='table_row',
                                  part=sheet['part'], table=sheet['part'], row=row['row'],
                                  column_count=len(rendered), merged_cells=sheet['merged']))
    warnings.append('엑셀은 보이는 시트의 저장값을 읽습니다. 수식은 실행하지 않으며 수식 셀은 계산 입력에서 제외합니다.')
    return texts or [''], ['text']*max(1, len(texts)), [], locations, warnings


def read_hwpx(path):
    texts, locations = [], []
    with archive(path) as value:
        if value.read('mimetype').strip() != b'application/hwp+zip':
            raise ValueError("HWPX 문서 형식을 확인하세요.")
        sections = sorted((n for n in value.namelist() if re.fullmatch(r'Contents/section\d+\.xml', n)),
                          key=lambda n: int(re.search(r'(\d+)\.xml$', n)[1]))
        if not sections:
            raise ValueError("HWPX 본문이 없습니다.")
        for part in sections:
            root = xml(value, part)
            def visit(node):
                tag = node.tag.rsplit('}', 1)[-1]
                if tag == 'tbl':
                    for row, tr in enumerate((n for n in node if n.tag.rsplit('}', 1)[-1] == 'tr'), 1):
                        cells = [_text(tc) for tc in tr if tc.tag.rsplit('}', 1)[-1] == 'tc']
                        append(' : '.join(cells), kind='table_row', row=row, column_count=len(cells))
                elif tag == 'p':
                    # Avoid duplicating nested table text as paragraph text.
                    own = ''.join(_text(child) for child in node if not any(n.tag.rsplit('}', 1)[-1] == 'tbl' for n in child.iter()))
                    append(own, kind='paragraph')
                    for child in node:
                        if any(n.tag.rsplit('}', 1)[-1] == 'tbl' for n in child.iter()):
                            visit(child)
                else:
                    for child in node:
                        visit(child)
            def append(text, **position):
                if text.strip():
                    if len(texts) >= MAX_ROWS or len(text) > 20000:
                        raise ValueError("한글 문서는 2000블록 이하만 지원합니다.")
                    texts.append(text.strip())
                    locations.append(dict(page=len(texts), physical_page=None, part=part, **position))
            visit(root)
    return texts or [''], ['text']*max(1, len(texts)), [], locations, ['HWPX의 그림·도형·원본 쪽 배치는 PDF 변환 후 확인하세요.']


def hwp_records(path):
    """Yield bounded (part, tag, level, payload) records; no preview fallback."""
    try:
        import olefile
    except ImportError:
        raise ValueError("HWP 읽기에는 requirements-office.txt의 olefile이 필요합니다. 또는 HWPX/PDF로 저장해 주세요.") from None
    with olefile.OleFileIO(str(path)) as value:
        header = value.openstream('FileHeader').read(256)
        if len(header) < 40 or not header.startswith(b'HWP Document File') or header[35] != 5:
            raise ValueError("HWP 5 문서만 지원합니다. HWPX/PDF로 저장해 주세요.")
        flags = struct.unpack_from('<I', header, 36)[0]
        if flags & ~1:
            raise ValueError("암호·배포용·보호·특수 HWP는 HWPX/PDF로 저장해 주세요.")
        sections = sorted((s for s in value.listdir() if len(s) == 2 and s[0] == 'BodyText' and re.fullmatch(r'Section\d+', s[1])),
                          key=lambda s: int(s[1][7:]))
        total, record_count = 0, 0
        for section in sections:
            if value.get_size(section) > MAX_XML:
                raise ValueError("한글 본문 크기 제한을 초과했습니다.")
            data = value.openstream(section).read()
            if flags & 1:
                decoder = zlib.decompressobj(-15)
                data = decoder.decompress(data, MAX_XML+1)
                trailer = decoder.unused_data
                valid_trailer = (not trailer or (len(trailer) == 8 and
                    struct.unpack('<II', trailer) == (zlib.crc32(data) & 0xffffffff, len(data) & 0xffffffff)))
                if len(data) > MAX_XML or not decoder.eof or not valid_trailer:
                    raise ValueError("HWP 압축 본문 크기·손상 여부를 확인하세요.")
            total += len(data)
            if total > MAX_BYTES:
                raise ValueError("HWP 전체 본문 크기 제한을 초과했습니다.")
            pos = 0
            while pos < len(data):
                if pos+4 > len(data):
                    raise ValueError("잘린 HWP 레코드입니다.")
                record = struct.unpack_from('<I', data, pos)[0]; pos += 4
                tag, size = record & 1023, record >> 20
                level = (record >> 10) & 1023
                if size == 4095:
                    if pos+4 > len(data):
                        raise ValueError("잘린 HWP 레코드입니다.")
                    size = struct.unpack_from('<I', data, pos)[0]; pos += 4
                if pos+size > len(data):
                    raise ValueError("잘린 HWP 본문입니다.")
                block = data[pos:pos+size]; pos += size
                record_count += 1
                if record_count > 100000:
                    raise ValueError('HWP 레코드 수 제한을 초과했습니다.')
                yield '/'.join(section), tag, level, block
        if not sections:
            raise ValueError('읽을 수 있는 HWP 본문이 없습니다.')


def hwp_text(block):
    clean, offset = bytearray(), 0
    while offset+2 <= len(block):
        code = struct.unpack_from('<H', block, offset)[0]
        if code in {*range(1, 10), 11, 12, *range(14, 24)}:
            clean.extend(' '.encode('utf-16le')); offset += 16
        else:
            if code >= 32 or code in (10, 13):
                clean.extend(block[offset:offset+2])
            offset += 2
    return clean.decode('utf-16le').strip()


def read_hwp(path):
    texts, locations = [], []
    for part, tag, level, block in hwp_records(path):
        if tag != 67: continue
        text = hwp_text(block)
        if text:
            if len(texts) >= MAX_ROWS or len(text) > 20000:
                raise ValueError('한글 문서는 2000블록 이하만 지원합니다.')
            texts.append(text)
            locations.append(dict(page=len(texts), physical_page=None, kind='paragraph', part=part))
    return texts or [''], ['text']*max(1,len(texts)), [], locations, ['HWP는 본문 텍스트만 읽습니다. 표의 셀 대응·그림·쪽 배치는 원본 대조 또는 HWPX/PDF 변환이 필요합니다.']


def read_office(path):
    path = Path(path)
    if not path.is_file() or path.stat().st_size > 20*1024*1024:
        raise ValueError("20MB 이하의 문서 파일을 사용하세요.")
    return {'.xlsx': read_xlsx, '.hwpx': read_hwpx, '.hwp': read_hwp}[path.suffix.lower()](path)
