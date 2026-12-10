"""P3가 질문 원문과 연결할 수 있는 M2 쟁점별 근거."""
from __future__ import annotations

import re
import unicodedata

from . import fetch, labor_terms as terms, statutes
from .article_references import original_span


def _highlights(question, expressions):
    normalized_question = unicodedata.normalize("NFKC", question).casefold()
    spans = set()
    for expression in expressions:
        # 공백이 다른 별칭도 원문에서 찾아 원래 문자열과 위치를 반환한다.
        normalized = terms.compact(expression)
        if not normalized:
            continue
        pattern = rf"[\s·・]*(?:{terms.PARTICLES})?[\s·・]*".join(map(re.escape, normalized))
        if normalized in {"공상", "일비", "꺾기", "태움", "반차"}:
            pattern = rf"(?<!\w){pattern}(?=(?:이|가|을|를|은|는|도|만|인데|이에요|이란)?(?!\w))"
        for match in re.finditer(pattern, normalized_question):
            if normalized == "가지급" and terms.compact(normalized_question[:match.start()]).endswith("추"):
                continue
            span = match.span() if question == normalized_question else original_span(question, *match.span(), casefold=True)
            if span[0] < span[1]:
                spans.add(span)
    # '공짜 야근'과 그 안의 '야근'처럼 포함되는 구절은 한 번만 강조한다.
    selected = []
    for start, end in sorted(spans, key=lambda span: (span[0], -span[1])):
        if not selected or end > selected[-1]["end"]:
            selected.append({"start": start, "end": end, "text": question[start:end]})
    return selected


def _pairs(records):
    return [(record["law"], record["article"]) for record in records]


def build_issue_links(question, categories, citations, document_clauses, matches, sources, plan):
    verified = dict(zip(_pairs(sources), sources))
    groups = []

    def add(kind, label, highlights, targets, questions=(), search_terms=()):
        targets = list(dict.fromkeys(targets))
        if not highlights:
            return
        groups.append({
            "kind": kind, "label": label, "highlights": highlights,
            "law_candidates": [{"law": law, "article": article} for law, article in targets],
            "law_refs": [verified[target] for target in targets if target in verified],
            "clarifications": list(questions), "search_terms": list(search_terms),
            "precedents": [], "administrative_cases": [], "case_status": "not_requested",
        })

    for law, article, text in dict.fromkeys(citations):
        questions = list(dict.fromkeys(question for match in matches if (law, article) in _pairs(match["law_targets"])
                                      for question in match["clarifications"]))
        add("citation", f"{law} {article}", _literal_highlights(question, text), [(law, article)], questions)

    for document in document_clauses:
        contract = plan and plan["standard_contract"]
        targets = [(contract["law"], contract["article"])] if contract and "계약" in document["document"] else []
        add("document_clause", f"{document['document']} {document['clause']}",
            _literal_highlights(question, document["text"]), targets,
            ["해당 문서 조항의 실제 문구와 그 조건이 적용된 기간을 확인할 수 있나요?"])

    for match in matches:
        highlights = _highlights(question, [*match["expressions"], *match["matched_terms"]])
        add("topic", match["search_terms"][0], highlights, _pairs(match["law_targets"]),
            match["clarifications"], match["search_terms"])

    for topic in terms.matched_topics(question, categories):
        highlights = _highlights(question, topic.aliases)
        targets = [(topic.law, statutes.article_label(key)) for key in terms.topic_articles(topic)]
        if any(set(targets).intersection(_pairs(group["law_candidates"])) and
               all(any(item["start"] >= span["start"] and item["end"] <= span["end"]
                       for span in group["highlights"]) for item in highlights) for group in groups):
            continue
        question_to_confirm = ("계약서에 기재된 수습 시작일·종료일과 수습 중 적용된 근로조건을 확인할 수 있나요?"
                               if topic.legal == "수습 근로조건" else
                               f"{topic.legal}과 관련해 언제 어떤 일이 있었고, 확인할 자료가 있나요?")
        add("topic", topic.legal, highlights, targets, questions=[question_to_confirm], search_terms=[topic.legal])

    groups.sort(key=lambda group: group["highlights"][0]["start"])
    for index, group in enumerate(groups, 1):
        group["issue_id"] = index
        refs = group["law_refs"]
        group["case_query"] = f"{refs[0]['law']} {refs[0]['article']}" if refs else next(iter(group["search_terms"]), None)
    return groups


def _literal_highlights(question, text):
    return [{"start": match.start(), "end": match.end(), "text": match[0]}
            for match in re.finditer(re.escape(text), question)] if text else []


def attach_cases(api, groups, reference_date=None):
    # P4와 같은 조문 검증을 쓰고 분석 요청당 최대 세 개의 대표 조문을 조회한다.
    targets = list(dict.fromkeys(target for group in groups if group["kind"] != "document_clause"
                                 for target in _pairs(group["law_refs"][:1])))[:3]
    if not targets:
        return
    warnings_before = set(api.warnings)
    precedents, interpretations = fetch.collect_article_cases(api, targets, limit=5,
                                                              reference_date=reference_date)
    lookup_failed = bool(set(api.warnings) - warnings_before)
    for group in groups:
        verified = set(_pairs(group["law_refs"]))
        if not verified.intersection(targets):
            continue
        for field, items in (("precedents", precedents), ("administrative_cases", interpretations)):
            group[field] = [case for case in items if verified.intersection(_pairs(case["related_articles"]))]
        group["case_status"] = ("success" if group["precedents"] or group["administrative_cases"] else
                                "error" if lookup_failed else "empty")
