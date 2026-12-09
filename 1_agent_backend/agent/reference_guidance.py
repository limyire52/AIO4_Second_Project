"""M1: 프로젝트의 질의회시집에서 보충 설명에 쓸 원문 위치를 찾는다."""
from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path

from pypdf import PdfReader

ROOT = Path(__file__).resolve().parents[2]
REFERENCE_DIR = ROOT / "reference"
WORD_RE = re.compile(r"[가-힣A-Za-z0-9]{2,}")
STOPWORDS = {"근로", "근로기준법", "관련", "경우", "내용", "확인", "문서", "질문", "대한", "있는", "필요", "합니다"}
QUESTION_WORDS = {"어떻게", "왜", "설명", "사례", "예시", "해석", "판단", "할까요", "하나요", "해주세요", "질의회시", "회시"}


def _terms(value: str) -> set[str]:
    words = {word.lower() for word in WORD_RE.findall(value) if word not in STOPWORDS}
    # 한글 복합어의 띄어쓰기 차이를 줄이되 일반적인 한 글자는 색인하지 않는다.
    words.update(value[i:i + 2] for i in range(len(value) - 1)
                 if all("가" <= char <= "힣" for char in value[i:i + 2]))
    return words


@lru_cache(maxsize=4)
def _index(path: str, mtime_ns: int) -> tuple[dict, ...]:
    """PDF가 바뀌면 수정 시각으로 색인을 다시 만든다. 파일은 읽기 전용이다."""
    reader = PdfReader(path)
    pages = []
    for number, page in enumerate(reader.pages, 1):
        raw = page.extract_text() or ""
        text = re.sub(r"\s+", " ", raw.replace("\x00", " ")).strip()
        if len(text) < 80:
            continue
        pages.append({"page": number, "text": text, "terms": _terms(text)})
    return tuple(pages)


def search_reference_guidance(query: str, limit: int = 2) -> list[dict]:
    """질문과 실제로 겹치는 쪽만 반환하며, 원문에 없는 회시를 만들지 않는다."""
    query_terms = _terms(query)
    focus = [word.rstrip("은는이가을를에") for word in WORD_RE.findall(query)
             if word not in QUESTION_WORDS and len(word) >= 4]
    if len(query_terms) < 2:
        return []
    results = []
    for pdf in sorted(REFERENCE_DIR.glob("*.pdf")):
        for page in _index(str(pdf), pdf.stat().st_mtime_ns):
            overlap = query_terms & page["terms"]
            meaningful = {term for term in overlap if len(term) > 2}
            if not meaningful and len(overlap) < 3:
                continue
            exact = sum(1 for word in focus if word in page["text"])
            # 짧은 공통 어휘가 많은 쪽보다 질문의 핵심 표현이 실린 쪽을 우선한다.
            if focus and not exact:
                continue
            score = exact * 30 + len(meaningful) * 3 + len(overlap)
            results.append((score, pdf, page))
    results.sort(key=lambda row: (-row[0], str(row[1]), row[2]["page"]))
    output = []
    for score, pdf, page in results[:max(0, min(limit, 3))]:
        start = next((page["text"].find(word) for word in focus if word in page["text"]), 0)
        start = max(0, start - 80)
        output.append({"title": pdf.name, "page": page["page"],
                       "excerpt": page["text"][start:start + 500],
                       "source_type": "reference_pdf", "score": score})
    return output


def verified_guidance(item: dict) -> bool:
    """응답에 표시하기 전에 제목·쪽수·발췌문을 PDF 원문과 재대조한다."""
    title, number, excerpt = item.get("title"), item.get("page"), item.get("excerpt")
    if not isinstance(title, str) or Path(title).name != title or not isinstance(number, int):
        return False
    pdf = REFERENCE_DIR / title
    if not pdf.is_file() or not isinstance(excerpt, str) or not excerpt:
        return False
    pages = _index(str(pdf), pdf.stat().st_mtime_ns)
    return any(page["page"] == number and excerpt in page["text"] for page in pages)
