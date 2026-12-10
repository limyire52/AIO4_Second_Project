"""Local table geometry -> payroll rows. No LLM, network, or converted files.

HWP cell coordinates follow Hancom HWP 5 table/list records (tables 65, 79, 80).
https://cdn.hancom.com/link/docs/한글문서파일형식_5.0_revision1.3.pdf
Ambiguous cells are never filled by carrying names/times into adjacent cells.
"""
from importlib import import_module
from pathlib import Path
import re
import struct

office = import_module('3_analytics.office_readers')
SUPPORTED = {'.xlsx', '.pdf', '.hwpx', '.hwp', '.png', '.jpg', '.jpeg'}
HEADER_LABELS = {'이름','성명','직원명','근로자명','날짜','일자','출근','퇴근','휴게','시급'}


def _sheet(part, rows, *, pages=None, basis='office_block', method='text', issues=()):
    if len(rows) > office.MAX_ROWS or sum(len(row) for row in rows) > office.MAX_CELLS:
        raise ValueError('근무표 행·셀 크기 제한을 초과했습니다.')
    result = dict(name=part, part=part, merged=False, rows=[], read_issues=list(issues),
                  location_basis=basis, extraction_method=method)
    result['notes_only'] = part.endswith('/notes')
    for index, row in enumerate(rows, 1):
        cells = {}
        for col, value in enumerate(row, 1):
            letter, n = '', col
            while n:
                n, digit = divmod(n-1, 26); letter = chr(65+digit)+letter
            cells[col] = dict(value=str(value or '').strip(), formula=False, ref=f'{letter}{index}')
        result['rows'].append(dict(row=index, cells=cells, source_page=(pages or {}).get(index)))
    return result


def _hwpx(path):
    sheets, paragraphs, block = [], [], 0
    # Use the same logical block numbering as the existing masked preview reader.
    with office.archive(path) as archive:
        if archive.read('mimetype').strip() != b'application/hwp+zip':
            raise ValueError('HWPX 형식을 확인하세요.')
        parts = sorted((n for n in archive.namelist() if re.fullmatch(r'Contents/section\d+\.xml', n)),
                       key=lambda n: int(re.search(r'(\d+)\.xml$', n)[1]))
        for part in parts:
            def visit(node):
                nonlocal block
                tag = node.tag.rsplit('}', 1)[-1]
                if tag == 'tbl':
                    rows, pages, issues, occupied = [], {}, [], set()
                    for index, tr in enumerate(n for n in node if n.tag.rsplit('}', 1)[-1] == 'tr'):
                        row = []
                        for fallback, tc in enumerate(n for n in tr if n.tag.rsplit('}', 1)[-1] == 'tc'):
                            addr = next((n for n in tc if n.tag.rsplit('}', 1)[-1] == 'cellAddr'), None)
                            span = next((n for n in tc if n.tag.rsplit('}', 1)[-1] == 'cellSpan'), None)
                            col = int(addr.get('colAddr')) if addr is not None else fallback
                            r = int(addr.get('rowAddr')) if addr is not None else index
                            if r != index or col < 0 or col > 255 or (r, col) in occupied:
                                issues.append('한글 표의 셀 위치가 중복되거나 지원 범위를 벗어납니다. 원본을 확인해 주세요.')
                                continue
                            occupied.add((r, col))
                            if (span is not None and int(span.get('rowSpan', '1')) != 1
                                    and office._text(tc).strip() not in HEADER_LABELS):
                                issues.append('행을 넘는 병합 셀이 있습니다. 이름·날짜·근무기록을 행별로 분리해 주세요.')
                            if any(n is not tc and n.tag.rsplit('}',1)[-1] == 'tbl' for n in tc.iter()):
                                issues.append('중첩 표의 근무기록은 원본 대조가 필요합니다.')
                            while len(row) <= col: row.append('')
                            row[col] = ' '.join(office._text(n) for n in tc.iter()
                                if n.tag.rsplit('}',1)[-1] == 'p' and not any(c.tag.rsplit('}',1)[-1] == 'tbl' for c in n.iter()))
                        if any(v.strip() for v in row):
                            block += 1; pages[len(rows)+1] = block
                        rows.append(row)
                    sheets.append(_sheet(f'{part}/table{len(sheets)+1}', rows, pages=pages, issues=issues))
                elif tag == 'p':
                    text = ''.join(office._text(child) for child in node
                        if not any(n.tag.rsplit('}',1)[-1] == 'tbl' for n in child.iter())).strip()
                    if text:
                        block += 1; paragraphs.append((text, block))
                    for child in node:
                        if any(n.tag.rsplit('}',1)[-1] == 'tbl' for n in child.iter()): visit(child)
                else:
                    for child in node: visit(child)
            visit(office.xml(archive, part))
    sheets.append(_sheet('hwpx/notes', [[t] for t, _ in paragraphs], pages={i:p for i,(_,p) in enumerate(paragraphs,1)}))
    return sheets


def _hwp(path):
    records = list(office.hwp_records(path))
    if len(records) > 100000: raise ValueError('HWP 레코드가 너무 많습니다.')
    sheets, notes, block, index = [], [], 0, 0
    while index < len(records):
        part, tag, level, payload = records[index]
        if tag == 71 and payload[:4] in (b' lbt', b'tbl '):
            end = index+1
            while end < len(records) and records[end][0] == part and records[end][2] > level: end += 1
            children = records[index+1:end]
            table = next((r for r in children if r[1] == 77 and r[2] == level+1), None)
            if table is None or len(table[3]) < 8: raise ValueError('HWP 표 크기를 읽지 못했습니다.')
            height, width = struct.unpack_from('<HH', table[3], 4)
            if not 0 < height <= office.MAX_ROWS or not 0 < width <= 256 or height*width > office.MAX_CELLS:
                raise ValueError('HWP 표 크기 제한을 초과했습니다.')
            rows, pages, issues, used, spans = [['']*width for _ in range(height)], {}, [], set(), []
            cell = None
            for _, child_tag, child_level, data in children:
                if child_tag == 71 and data[:4] in (b' lbt', b'tbl '):
                    issues.append('중첩 HWP 표는 계산 전에 원본 확인이 필요합니다.')
                if child_tag == 72 and child_level == level+1:
                    cell = None
                    # Real HWP5 uses an 8-byte list header. Reject ambiguous offsets.
                    if len(data) < 34: continue  # captions are not cells
                    col, row, cs, rs = struct.unpack_from('<HHHH', data, 8)
                    if not (cs > 0 and rs > 0 and col+cs <= width and row+rs <= height):
                        issues.append('HWP 셀 주소·병합 범위를 확인해 주세요.'); continue
                    if (row,col) in used: issues.append('HWP 셀 주소가 중복됩니다.'); continue
                    used.add((row,col)); cell = (row,col)
                    if rs != 1: spans.append((row,col))
                if child_tag == 67:
                    text = office.hwp_text(data)
                    if text:
                        block += 1
                        if cell:
                            r,c = cell; rows[r][c] += (' ' if rows[r][c] else '')+text
                            pages.setdefault(r+1, block)
            if any(rows[r][c].strip() not in HEADER_LABELS for r,c in spans):
                issues.append('행을 넘는 병합 셀은 근무기록을 행별로 분리해 주세요.')
            sheets.append(_sheet(f'{part}/table{len(sheets)+1}',rows,pages=pages,issues=issues))
            index = end; continue
        if tag == 67:
            text = office.hwp_text(payload)
            if text: block += 1; notes.append((text, block))
        index += 1
    sheets.append(_sheet('hwp/notes',[[t] for t,_ in notes],pages={i:p for i,(_,p) in enumerate(notes,1)}))
    return sheets


def _local_ocr_ready():
    import os
    root = Path(os.environ.get('M3_RAPIDOCR_MODEL_DIR', Path(__file__).parent/'.ocr_models'))
    # Prevent the OCR library from downloading models implicitly.
    return all((root/name).is_file() for name in ('ch_PP-OCRv5_det_mobile.onnx','korean_PP-OCRv5_rec_mobile.onnx'))


def _cluster(values, tolerance=4):
    groups = []
    for value in sorted(values):
        if groups and value-groups[-1][-1] <= tolerance: groups[-1].append(value)
        else: groups.append([value])
    return [sum(g)/len(g) for g in groups]


def _ocr_grid(image, part, page, basis):
    """Map local OCR boxes to enclosed ruled-table cells, never text order."""
    import cv2
    import numpy as np
    if not _local_ocr_ready(): raise ValueError('로컬 OCR 모델이 없습니다. 설치·다운로드 승인이 필요합니다.')
    readers = import_module('3_analytics.document_readers')
    text = readers._recognize_with_positions(image)
    tokens = text.ocr_tokens
    gray = cv2.cvtColor(np.array(image), cv2.COLOR_RGB2GRAY)
    binary = cv2.threshold(gray, 180, 255, cv2.THRESH_BINARY_INV)[1]
    h, w = gray.shape
    horizontal = cv2.morphologyEx(binary, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT,(max(25,w//40),1)))
    vertical = cv2.morphologyEx(binary, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT,(1,max(15,h//100))))
    lines = cv2.dilate(cv2.bitwise_or(horizontal,vertical), np.ones((2,2),np.uint8))
    contours,_ = cv2.findContours(lines,cv2.RETR_LIST,cv2.CHAIN_APPROX_SIMPLE)
    boxes = [cv2.boundingRect(c) for c in contours]
    boxes = [(x,y,x+cw,y+ch) for x,y,cw,ch in boxes if cw>=30 and ch>=16 and cw<w*.98 and ch<h*.9]
    if len(boxes)>3000 or len(tokens)>10000:
        raise ValueError('이미지 표의 셀·텍스트 수가 너무 많습니다. 문서를 나누어 올려주세요.')
    # Keep the smallest enclosing cell shapes; outer table rectangles contain cells.
    boxes = [b for b in boxes if not any(b!=c and b[0]<=c[0] and b[1]<=c[1] and b[2]>=c[2] and b[3]>=c[3]
                 and (b[2]-b[0])*(b[3]-b[1]) > 1.1*(c[2]-c[0])*(c[3]-c[1]) for c in boxes)]
    xs = _cluster([x for b in boxes for x in (b[0],b[2])])
    ys = _cluster([y for b in boxes for y in (b[1],b[3])])
    if len(xs)<3 or len(ys)<3 or len(xs)>257 or len(ys)>office.MAX_ROWS:
        return [_sheet(part, [[str(text)]], basis=basis, method='ocr', pages={1:page},
            issues=['이미지 표의 셀 경계를 확실히 읽지 못했습니다. 선명한 정면 이미지 또는 표가 있는 PDF·HWPX를 올려주세요.'])]
    rows, notes, issues = [['']*(len(xs)-1) for _ in range(len(ys)-1)], [], []
    for token in sorted(tokens, key=lambda t:(min(p[1] for p in t['box']),min(p[0] for p in t['box']))):
        tx=sum(p[0] for p in token['box'])/4; ty=sum(p[1] for p in token['box'])/4
        matches=[b for b in boxes if b[0]<=tx<=b[2] and b[1]<=ty<=b[3]]
        if len(matches)!=1:
            notes.append([token['text']]); continue
        b=matches[0]; r=min(range(len(ys)),key=lambda i:abs(ys[i]-b[1])); c=min(range(len(xs)),key=lambda i:abs(xs[i]-b[0]))
        if r>=len(rows) or c>=len(rows[r]): continue
        rows[r][c] += (' ' if rows[r][c] else '')+token['text']
    for b in boxes:
        r=min(range(len(ys)),key=lambda i:abs(ys[i]-b[1])); c=min(range(len(xs)),key=lambda i:abs(xs[i]-b[0]))
        end_r=min(range(len(ys)),key=lambda i:abs(ys[i]-b[3])); end_c=min(range(len(xs)),key=lambda i:abs(xs[i]-b[2]))
        if r>=len(rows) or c>=len(rows[r]): continue
        if (end_r-r>1 or end_c-c>1) and r>=2 and rows[r][c].strip():
            issues.append('이미지 근무기록에 병합되거나 경계가 누락된 셀이 있습니다. 이름·날짜·기록을 셀별로 분리한 원본을 올려주세요.')
    return [_sheet(part,rows,pages={i:page for i in range(1,len(rows)+1)},basis=basis,method='ocr',issues=list(dict.fromkeys(issues))),
            _sheet(part+'/notes',notes,pages={i:page for i in range(1,len(notes)+1)},basis=basis,method='ocr')]


def _pdf(path):
    import pymupdf
    from PIL import Image
    sheets=[]
    with pymupdf.open(path) as doc:
        if doc.needs_pass or not 0 < len(doc) <= 100: raise ValueError('암호 없는 100쪽 이하 PDF를 사용하세요.')
        for number,page in enumerate(doc,1):
            tables=page.find_tables().tables
            if tables:
                for index,table in enumerate(tables,1):
                    rows=table.extract()
                    sheets.append(_sheet(f'pdf/{number}/table{index}',rows,
                        pages={i:number for i in range(1,len(rows)+1)},basis='pdf_page'))
                # Notes retain conditions/year; table contents are not duplicated as rows.
                notes=page.get_text('text').splitlines()
                sheets.append(_sheet(f'pdf/{number}/notes',[[v] for v in notes],
                    pages={i:number for i in range(1,len(notes)+1)},basis='pdf_page'))
            else:
                scale=min(200/72,3000/max(page.rect.width,page.rect.height))
                pix=page.get_pixmap(matrix=pymupdf.Matrix(scale,scale),alpha=False)
                with Image.frombytes('RGB',(pix.width,pix.height),pix.samples) as image:
                    sheets.extend(_ocr_grid(image,f'pdf/{number}',number,'pdf_page'))
    return sheets


def read_roster(path):
    path=Path(path)
    if not path.is_file() or path.stat().st_size>20*1024*1024: raise ValueError('20MB 이하 문서를 사용하세요.')
    suffix=path.suffix.lower()
    if suffix=='.xlsx': return office.read_workbook(path)
    if suffix=='.hwpx': sheets = _hwpx(path)
    elif suffix=='.hwp': sheets = _hwp(path)
    elif suffix=='.pdf': sheets = _pdf(path)
    if suffix in {'.png','.jpg','.jpeg'}:
        from PIL import Image, ImageOps
        import_module('3_analytics.document_readers').validate_image(path)
        with Image.open(path) as source, ImageOps.exif_transpose(source) as oriented:
            with oriented.convert('RGB') as image:
                image.thumbnail((3000,3000))
                sheets = _ocr_grid(image,'image/1',1,'image')
    elif suffix not in {'.pdf','.hwpx','.hwp'}:
        raise ValueError('지원하지 않는 근무표 파일입니다.')
    # A title outside a table can supply its year; never invent the current year.
    years = {y for s in sheets for r in s['rows'] for c in r['cells'].values()
             for y in re.findall(r'(\d{4})\s*년',str(c['value']))}
    if len(years)==1:
        for sheet in sheets: sheet['year']=next(iter(years))
    return sheets
