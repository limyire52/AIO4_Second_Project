"""Authorized page preview and conservative evidence-location matching."""
from __future__ import annotations

from contextlib import closing
from io import BytesIO
from pathlib import Path
from functools import lru_cache
import re

from PIL import Image, ImageOps, ImageDraw, ImageFont

# Rendering reference (no copied code): https://github.com/pypdfium2-team/pypdfium2
# OCR box reference (no copied code): https://github.com/RapidAI/RapidOCR
# Pillow image drawing reference (no copied code): https://github.com/python-pillow/Pillow
def _docx_font():
    for name in ("C:/Windows/Fonts/malgun.ttf", "C:/Windows/Fonts/NotoSansKR-VF.ttf"):
        if Path(name).is_file():
            return ImageFont.truetype(name, 24)
    raise ValueError("한글 문서 이미지용 글꼴을 찾을 수 없습니다.")


def _docx_lines(value: str, font, limit: int = 980) -> list[str]:
    lines, current = [], ""
    for char in value:
        if char == "\n":
            lines.append(current)
            current = ""
        elif font.getlength(current + char) > limit and current:
            lines.append(current)
            current = char
        else:
            current += char
    lines.append(current)
    return lines


def _docx_page(path: Path, page: int, terms: list[str] | None = None) -> tuple[Image.Image, tuple[int, int, int, int], list[dict[str, float]]]:
    texts, _, _, _ = _readers().read_text_document(path)
    if page < 1 or page > len(texts):
        raise ValueError("존재하지 않는 DOCX 블록입니다.")
    # M3's page number is a logical paragraph/table-row index, not a printed page.
    # Bound image height for long documents while keeping the selected block in view.
    first = max(0, min(page - 1 - 50, max(0, len(texts) - 100)))
    last = min(len(texts), first + 100)
    office = path.suffix.lower() in {'.xlsx', '.hwpx', '.hwp'}
    if office:
        first, last = max(0, page-2), min(len(texts), page+1)
    font = _docx_font()
    rows = [(index, _docx_lines(texts[index][:1000] + (' … 원본 확인' if len(texts[index]) > 1000 else ''), font)
             if office else _docx_lines(texts[index], font)) for index in range(first, last)]
    height = 130 + sum(18 + 36 * max(1, len(lines)) for _, lines in rows)
    image = Image.new("RGB", (1160, height), "white")
    draw = ImageDraw.Draw(image)
    draw.text((60, 28), "문서 추출 내용 · 원본 서식과 다를 수 있습니다", font=font, fill="#25395b")
    draw.line((60, 83, 1100, 83), fill="#cbd7e7", width=2)
    y = 104
    selected = (0, 0, 0, 0)
    term_boxes = []
    exact_terms = list(dict.fromkeys(term for term in terms or [] if term and texts[page-1].count(term) == 1))
    for index, lines in rows:
        top = y - 5
        for line in lines:
            if index == page - 1:
                for term in exact_terms:
                    if line.count(term) == 1:
                        start = line.index(term)
                        left = 75 + font.getlength(line[:start])
                        right = left + font.getlength(term)
                        term_boxes.append({"x": left / image.width, "y": (y - 5) / image.height,
                                           "width": (right - left) / image.width, "height": 40 / image.height,
                                           "term": term})
            draw.text((75, y), line, font=font, fill="#17243b")
            y += 36
        bottom = y + 5
        if index == page - 1:
            selected = (60, top, 1100, bottom)
        y += 18
    return image, selected, term_boxes


def page_image(path: Path, page: int) -> Image.Image:
    if page < 1:
        raise ValueError("쪽수는 1부터 시작합니다.")
    if path.suffix.lower() == ".pdf":
        import pypdfium2 as pdfium
        with pdfium.PdfDocument(str(path)) as pdf:
            if page > len(pdf):
                raise ValueError("존재하지 않는 쪽입니다.")
            with closing(pdf[page - 1]) as source:
                scale = min(150 / 72, 2400 / max(source.get_size()))
                with closing(source.render(scale=scale)) as bitmap:
                    return bitmap.to_pil().convert("RGB")
    if path.suffix.lower() in {'.docx', '.xlsx', '.hwpx', '.hwp'}:
        image, _, _ = _docx_page(path, page)
        return image
    if path.suffix.lower() in {".png", ".jpg", ".jpeg"} and page == 1:
        with Image.open(path) as source:
            with ImageOps.exif_transpose(source) as oriented:
                with oriented.convert("RGBA") as rgba:
                    image = Image.new("RGB", rgba.size, "white")
                    image.paste(rgba, mask=rgba.getchannel("A"))
                image.thumbnail((3000, 3000), Image.Resampling.LANCZOS)
                return image
    raise ValueError("이 형식의 원문 이미지는 현재 표시할 수 없습니다.")


def page_png(path: Path, page: int) -> bytes:
    with page_image(path, page) as image:
        output = BytesIO()
        image.save(output, format="PNG")
        return output.getvalue()


def _normalized(value: str) -> str:
    return re.sub(r"[^0-9A-Za-z가-힣]", "", value).casefold()


@lru_cache(maxsize=1)
def _readers():
    from importlib import util
    readers_path = Path(__file__).resolve().parents[2] / "3_analytics" / "document_readers.py"
    spec = util.spec_from_file_location("m3_preview_readers", readers_path)
    readers = util.module_from_spec(spec)
    spec.loader.exec_module(readers)
    return readers


def _pdf_text_boxes(path: Path, page: int, raw_text: str) -> list[dict[str, float]]:
    """Use embedded PDF character positions before falling back to page OCR."""
    import pypdfium2 as pdfium
    with pdfium.PdfDocument(str(path)) as pdf:
        if page < 1 or page > len(pdf):
            raise ValueError("존재하지 않는 쪽입니다.")
        with closing(pdf[page - 1]) as source:
            if source.get_rotation() != 0:
                return []
            width, height = source.get_size()
            with closing(source.get_textpage()) as textpage:
                content = textpage.get_text_range()
                if len(content) != textpage.count_chars():
                    return []  # PDFium may insert characters without char boxes.
                indexed = [(char.casefold(), index) for index, char in enumerate(content)
                           if re.fullmatch(r"[0-9A-Za-z가-힣]", char)]
                compact = "".join(char for char, _ in indexed)
                wanted = _normalized(raw_text)
                if not wanted or compact.count(wanted) != 1:
                    return []
                start = compact.find(wanted)
                boxes = []
                for _, index in indexed[start:start + len(wanted)]:
                    left, bottom, right, top = textpage.get_charbox(index)
                    if right <= left or top <= bottom:
                        continue
                    boxes.append((left, bottom, right, top))
                if not boxes:
                    return []
                # Merge characters on the same printed line into one overlay.
                rows: list[list[tuple[float, float, float, float]]] = []
                for box in boxes:
                    center = (box[1] + box[3]) / 2
                    if rows and abs(center - sum((item[1] + item[3]) / 2 for item in rows[-1]) / len(rows[-1])) < 5:
                        rows[-1].append(box)
                    else:
                        rows.append([box])
                return [{"x": max(0, min(item[0] for item in row)) / width,
                         "y": max(0, height - max(item[3] for item in row)) / height,
                         "width": (max(item[2] for item in row) - min(item[0] for item in row)) / width,
                         "height": (max(item[3] for item in row) - min(item[1] for item in row)) / height}
                        for row in rows]


def roster_pdf_cell_boxes(path: Path, page: int, raw_text: str,
                          source_part: str, source_cell: str) -> list[dict[str, float]]:
    """Locate a verified roster table cell when repeated shifts defeat text search."""
    if path.suffix.lower() != '.pdf' or not raw_text:
        return []
    part = re.fullmatch(r'pdf/([1-9]\d{0,2})/table([1-9]\d{0,2})', source_part)
    cell = re.fullmatch(r'([A-Z]{1,2})([1-9]\d{0,3})', source_cell)
    if not part or not cell or int(part[1]) != page:
        return []
    row = int(cell[2]) - 1
    column = 0
    for letter in cell[1]:
        column = column * 26 + ord(letter) - ord('A') + 1
    column -= 1
    import pymupdf
    with pymupdf.open(path) as pdf:
        if page < 1 or page > len(pdf):
            return []
        source = pdf[page - 1]
        if source.rotation != 0:
            return []
        tables = source.find_tables().tables
        table_index = int(part[2]) - 1
        if table_index >= len(tables):
            return []
        table = tables[table_index]
        if row >= table.row_count or column >= table.col_count:
            return []
        found = table.extract()[row][column]
        wanted = _normalized(raw_text)
        if not found or not wanted or _normalized(found) != wanted:
            return []
        bounds = table.rows[row].cells[column]
        if bounds is None:
            return []
        left, top, right, bottom = bounds
        page_rect = source.rect
        if not (page_rect.x0 <= left < right <= page_rect.x1 and
                page_rect.y0 <= top < bottom <= page_rect.y1):
            return []
        return [{"x": (left - page_rect.x0) / page_rect.width,
                 "y": (top - page_rect.y0) / page_rect.height,
                 "width": (right - left) / page_rect.width,
                 "height": (bottom - top) / page_rect.height}]


def evidence_boxes(path: Path, page: int, raw_text: str, terms: list[str] | None = None) -> list[dict[str, float]]:
    """Return boxes only for a unique exact OCR sequence; uncertain matches stay unmarked."""
    if not raw_text or len(raw_text) > 300:
        return []
    if path.suffix.lower() in {'.docx', '.xlsx', '.hwpx', '.hwp'}:
        texts, _, _, _ = _readers().read_text_document(path)
        if page < 1 or page > len(texts):
            raise ValueError("존재하지 않는 DOCX 블록입니다.")
        if terms:
            # 특정 셀 값이 이 블록에 정확히 한 번 나타날 때 그 글자 범위만 표시한다.
            selected_terms = list(dict.fromkeys(term for term in terms if isinstance(term, str) and term.strip()))
            if len(selected_terms) > 5 or any(len(term) > 80 for term in selected_terms):
                return []
            image, _, found = _docx_page(path, page, selected_terms)
            with image:
                if {box['term'] for box in found} != set(selected_terms):
                    return []
                return [{key: box[key] for key in ('x', 'y', 'width', 'height')} for box in found]
        wanted = _normalized(raw_text)
        visible = texts[page-1][:1000] if path.suffix.lower() != '.docx' else texts[page-1]
        if not wanted or wanted not in _normalized(visible):
            return []
        image, (left, top, right, bottom), _ = _docx_page(path, page)
        with image:
            return [{"x": left / image.width, "y": top / image.height,
                     "width": (right - left) / image.width,
                     "height": (bottom - top) / image.height}]
    if path.suffix.lower() == ".pdf":
        if terms:
            selected_terms = list(dict.fromkeys(term for term in terms if isinstance(term, str) and term.strip()))
            if len(selected_terms) > 5 or any(len(term) > 80 for term in selected_terms):
                return []
            matched = [_pdf_text_boxes(path, page, term) for term in selected_terms]
            # PDF 한 쪽에서 모든 셀 값이 각각 한 번만 일치할 때만 표시한다.
            if matched and all(matched):
                return [box for group in matched for box in group]
        direct = _pdf_text_boxes(path, page, raw_text)
        if direct:
            return direct
    with page_image(path, page) as image:
        result = _readers()._engine()(image)
        texts = list(result.txts) if result.txts is not None else []
        boxes = list(result.boxes) if result.boxes is not None else []
        if len(texts) != len(boxes):
            return []
        wanted = _normalized(raw_text)
        matches = []
        for start in range(len(texts)):
            combined = ""
            for end in range(start, min(start + 4, len(texts))):
                combined += _normalized(texts[end])
                if combined == wanted:
                    matches.append((start, end))
                    break
                if not wanted.startswith(combined):
                    break
        if len(matches) != 1:
            return []
        start, end = matches[0]
        width, height = image.size
        result_boxes = []
        for box in boxes[start:end + 1]:
            x_values, y_values = [float(point[0]) for point in box], [float(point[1]) for point in box]
            result_boxes.append({"x": min(x_values) / width, "y": min(y_values) / height,
                                 "width": (max(x_values) - min(x_values)) / width,
                                 "height": (max(y_values) - min(y_values)) / height})
        return result_boxes
