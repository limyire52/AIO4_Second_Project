"""현장 표현으로 공식 자료를 검색해 법령 조회와 답변에 근거를 전달한다."""
from __future__ import annotations

import json
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

from .labor_terms import PARTICLES, compact


@lru_cache(maxsize=1)
def _documents():
    return json.loads(Path(__file__).with_name("workplace_sources.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=512)
def _tolerant_pattern(value: str) -> re.Pattern:
    """글자 사이에 조사가 하나 끼어도 같은 표현으로 찾는 정규식."""
    return re.compile(rf"(?:{PARTICLES})?".join(map(re.escape, value)))


def semantic_guides(reference_date: str) -> tuple:
    """Use existing guidance text, limited to materials available on the reference date."""
    return tuple(
        (" ".join((document["title"] + ".", document["summary"], *document["clarifications"])),
         tuple(tuple(pair) for pair in document["law_targets"]))
        for document in _documents() if document["law_targets"] and
        all(value <= reference_date for value in (
            document.get("date", ""), document.get("start_date", ""),
            document.get("attachment", {}).get("edition_effective_date", ""),
        ))
    )


def retrieve_workplace_context(question, reference_date=None, article_targets=(), limit=6):
    normalized = compact(question)
    words = unicodedata.normalize("NFKC", question).casefold()
    explicit = set(article_targets)
    matches = []
    for document in _documents():
        edition_date = document.get("attachment", {}).get("edition_effective_date")
        if edition_date and reference_date and reference_date < edition_date:
            continue
        targets = [tuple(target) for target in document["law_targets"]]
        aliases = [alias for alias in document["aliases"] if _matches_alias(alias, normalized, words)]
        keywords = [term for term in document["search_terms"] if compact(term) in normalized]
        exact = explicit.intersection(targets)
        if not (aliases or keywords or exact):
            continue
        score = 30 * len(exact) + 10 * max((len(compact(alias)) for alias in aliases), default=0) + len(keywords)
        matches.append((score, aliases, keywords, document))
    ranked = sorted(matches, key=lambda match: (-match[0], match[3]["id"]))[:limit]
    return {
        "matches": [
            {"source_id": document["id"], "expressions": aliases, "matched_terms": keywords,
             "search_terms": list(document["search_terms"]),
             "law_targets": [{"law": law, "article": article} for law, article in document["law_targets"]],
             "clarifications": list(document["clarifications"])}
            for _, aliases, keywords, document in ranked
        ],
        "evidence": [
            {key: document[key] for key in ("id", "source_type", "title", "url", "summary", "date", "start_date", "attachment")
             if key in document}
            for _, _, _, document in ranked
            if not reference_date or all(document.get(key, "") <= reference_date for key in ("date", "start_date"))
        ],
    }


# 두 글자 별칭은 다른 단어 안에 우연히 들어가기 쉽다('1년 이상 계속' → '상계').
# 앞 글자가 조사·어미로 끝나면 별개 단어로 보고 매칭하지 않는다.
_SHORT_ALIAS_PRECEDING = "이가을를은는의에도만과와로서나며"


def _short_alias_matches(value, words):
    return re.search(rf"(?<![{_SHORT_ALIAS_PRECEDING}]){re.escape(value)}", words) is not None


def _matches_alias(alias, normalized, words):
    value = compact(alias)
    annex = re.fullmatch(r"(.+)별표([0-9]+)", value)
    if annex:
        prefix = re.escape(annex[1]) + "별표"
        lists = re.findall(rf"{prefix}([0-9]+(?:(?:[,·ㆍ/]|및)(?:별표)?[0-9]+)*)(?![0-9]|의[0-9])",
                           re.sub(r"\s+", "", words))
        return any(annex[2] in re.findall(r"[0-9]+", numbers) for numbers in lists)
    if value in {"공상", "일비", "꺾기", "태움", "반차"}:
        # 문장 끝의 독립 단어와 조사가 붙은 표현을 포함한다.
        return re.search(rf"(?<!\w){value}(?:이|가|을|를|은|는|도|만|인데|이에요|이란)?(?!\w)", words) is not None
    if len(value) <= 2:
        return _short_alias_matches(value, words)
    if value in normalized:
        return True
    # 두 글자 이하는 오탐이 커서 글자 그대로만 찾는다.
    # 3글자 별칭은 조사를 건너뛰면 앞 단어에 붙어 다른 말이 된다(예: '재요양' ↔ '산재로 요양').
    # 4글자 이상일 때만 글자 사이 조사를 허용한다.
    return len(value) >= 4 and _tolerant_pattern(value).search(normalized) is not None


def main():
    from argparse import ArgumentParser
    from datetime import date

    parser = ArgumentParser(description="M2 현장어 매핑의 검색 후보와 확인 질문을 출력합니다.")
    parser.add_argument("question", help="개인정보를 제외한 현장 표현 또는 법조문")
    parser.add_argument("--reference-date", type=date.fromisoformat, metavar="YYYY-MM-DD")
    args = parser.parse_args()

    from .article_references import parse_article_references, split_article_scope

    targets, unsupported = split_article_scope(parse_article_references(args.question))
    reference_date = args.reference_date.isoformat() if args.reference_date else None
    context = retrieve_workplace_context(args.question, reference_date, targets)
    if unsupported:
        context["unsupported_references"] = unsupported
    print(json.dumps(context, ensure_ascii=True))


if __name__ == "__main__":
    main()
