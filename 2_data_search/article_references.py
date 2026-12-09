"""질의에 명시된 법령명과 조문 번호를 연결한다."""
from __future__ import annotations

import re
import unicodedata
from bisect import bisect_right

from .labor_terms import LABOR, LABOR_LAWS, compact

ARTICLE_PATTERN = re.compile(
    r"제\s*(?P<number>[0-9]{1,4})\s*(?:조(?:\s*의\s*(?P<branch_after>[0-9]{1,2})(?![0-9]))?"
    r"|의\s*(?P<branch_before>[0-9]{1,2})\s*조)(?!\s*의\s*[0-9])"
)
_SUFFIX = r"시행\s*규칙|시행\s*령"
_TITLE_END = r"법률|헌법|법|조례|규칙|규정"
_KNOWN = {compact(name): name for name in LABOR_LAWS}
_KNOWN_NAMES = "|".join(r"\s*".join(map(re.escape, compact(name)))
                        for name in sorted(LABOR_LAWS, key=len, reverse=True))
_QUALIFIER = re.compile(
    rf"(?P<quoted>[「『《][^」』》]*(?:{_TITLE_END}|{_SUFFIX})\s*[」』》](?:\s*(?:{_SUFFIX}))?)\s*$"
    rf"|(?P<known>(?:{_KNOWN_NAMES})(?:\s*(?:{_SUFFIX}))?)\s*$"
    rf"|(?P<relative>(?:같은\s*법\s*)?(?:{_SUFFIX})|같은\s*법)\s*$"
    rf"|(?P<other>\b(?:[가-힣A-Za-z0-9]+(?:{_TITLE_END})|"
    rf"[^,;!?。\r\n]*?(?:관한|위한)\s*법률)(?:\s*(?:{_SUFFIX}))?)\s*$"
)
_LAWS_QUOTED = str.maketrans("", "", "「」『』《》")
_BARE_SUFFIXES = {"시행령", "시행규칙"}
_GENERAL_WORDS = {"방법", "기법", "수법", "문법", "용법"}
_DOCUMENT = re.compile(
    r"(?P<name>(?:[가-힣]+\s*)?계약서|(?:근로|고용|연봉)\s*계약|(?:급여|임금)\s*명세서|"
    r"취업\s*규칙|단체\s*협약|사(?:내\s*규정|규))"
    r"[」』》\"']?\s*(?:의|상)?\s*(?:\(\s*)?$"
)
_QUERY_ARTICLE = re.compile(r"(?P<marker>제)?" + ARTICLE_PATTERN.pattern.removeprefix("제"))
_LIST_CONNECTOR = re.compile(r"\s*(?:(?:,|·|ㆍ|/|~|및|또는|부터|까지|과|와)\s*)*")


def article_parts(match: re.Match) -> tuple[int, int]:
    return int(match["number"]), int(match["branch_after"] or match["branch_before"] or 0)


def original_span(text, start, end, *, casefold=False):
    # NFKC에서 ‘㈜’처럼 늘어나는 문자가 앞에 있어도 질문의 원문을 보존한다.
    boundaries = range(len(text) + 1)

    def normalized_length(offset):
        prefix = unicodedata.normalize("NFKC", text[:offset])
        return len(prefix.casefold() if casefold else prefix)

    first = bisect_right(boundaries, start, key=normalized_length) - 1
    last = bisect_right(boundaries, end, key=normalized_length) - 1
    return first, last


def parse_article_references(
    text: str, default_law: str | None = LABOR, *, inherit_unqualified: bool = True,
) -> list[tuple[str, str]]:
    """조문 앞의 법령명을 찾고, 필요하면 같은 목록의 후속 조문에도 적용한다."""
    citations, _ = split_question_references(text, default_law, inherit_unqualified=inherit_unqualified)
    return list(dict.fromkeys((law, article) for law, article, _ in citations))


def split_question_references(text, default_law=LABOR, *, inherit_unqualified=True):
    """법령 인용과 사문서 내 위치를 원문에서 분리한다."""
    normalized = unicodedata.normalize("NFKC", text)
    citations, document_clauses = [], []
    law = default_law
    document = None
    previous_end = 0
    for match in _QUERY_ARTICLE.finditer(normalized):
        start = match.start() if match["marker"] else match.start("number")
        prefix = normalized[previous_end:start].rstrip(" \t\r\n:：/([{")
        named_document = _DOCUMENT.search(prefix)
        if not match["marker"] and not (named_document or (document and _LIST_CONNECTOR.fullmatch(prefix))):
            continue
        if document and not _LIST_CONNECTOR.fullmatch(prefix):
            document = None
        prefix = re.sub(r"(?<=[법령칙례정」』》])\s*[상의]$", "", prefix)
        qualifier = _QUALIFIER.search(prefix)
        number, branch = article_parts(match)
        label = f"제{number}조" + (f"의{branch}" if branch else "")
        if named_document or document:
            if named_document:
                document = named_document["name"]
                start = previous_end + named_document.start()
            first, last = (start, match.end()) if text == normalized else original_span(text, start, match.end())
            document_clauses.append({"document": document, "clause": label, "text": text[first:last]})
            previous_end = match.end()
            continue
        if qualifier:
            raw = qualifier[0].translate(_LAWS_QUOTED).strip()
            title = compact(raw).removeprefix("같은법") if qualifier["relative"] else compact(raw)
            if title in _BARE_SUFFIXES:
                if law:
                    base = re.sub(r"\s*시행\s*(?:령|규칙)$", "", law)
                    compound = f"{base} {title}"
                    law = _KNOWN.get(compact(compound), compound)
            elif title and title not in _GENERAL_WORDS:
                law = _KNOWN.get(title, " ".join(raw.split()))
        if law and (inherit_unqualified or qualifier):
            start = previous_end + qualifier.start() if qualifier else start
            first, last = (start, match.end()) if text == normalized else original_span(text, start, match.end())
            citations.append((law, label, text[first:last]))
        previous_end = match.end()
    return citations, document_clauses


def split_article_scope(references):
    supported = []
    unsupported = []
    for law, article in references:
        if law in LABOR_LAWS:
            supported.append((law, article))
        else:
            unsupported.append({"law": law, "article": article})
    return supported, unsupported
