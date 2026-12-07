"""M2 질문을 기준일의 노동관계 법령 조문에 매핑한다."""
from __future__ import annotations

import re
from importlib import import_module
from typing import Any

# M1은 이 파일을 경로로 로드한다. 내부 모듈은 저장소 루트에서 패키지명으로 로드한다.
terms = import_module("2_data_search.labor_terms")
statutes = import_module("2_data_search.statutes")
drf = import_module("2_data_search.law_api")
analytics = import_module("2_data_search.calculation_requirements")
retrieval = import_module("2_data_search.workplace_retrieval")
references = import_module("2_data_search.article_references")
issue_links = import_module("2_data_search.issue_links")


def _official_candidates(api, everyday, legal):
    scores = {}
    source_queries = [
        ("aiSearch", "법령명", everyday, {"search": 0, "display": 30}),
        *(("lstrmRltJo", "법령명", term, {"detail": True}) for term in legal[:2]),
    ]
    names = {terms.compact(name): name for name in terms.LABOR_LAWS}
    for target, name_field, query, params in source_queries:
        if not query:
            continue
        root = api.optional(target, query=query, **params)
        for index, row in enumerate(drf.rows(root, name_field)):
            law = names.get(terms.compact(drf.field(row, name_field)))
            key = statutes.article_key(drf.field(row, "조문번호", "조번호"),
                                       drf.field(row, "조문가지번호", "조가지번호"))
            if law and key:
                item = (law, statutes.article_label(key))
                scores[item] = max(scores.get(item, 0), max(12, 28 - index))
    return scores


def _find_articles(api, issue, as_of, limit, explicit, calculation_plan, topics, workplace_matches):
    name_only = next((name for name in terms.LABOR_LAWS
                      if terms.compact(issue.strip(" 「」")) == terms.compact(name)), None)
    if name_only:
        return statutes.law_articles(api, name_only, as_of)[:limit], []
    scores = explicit.copy()
    mappings = []
    legal = []
    if not scores or topics or workplace_matches:
        grounded = list(dict.fromkeys(term for match in workplace_matches for term in match["search_terms"]))
        everyday = [topic.everyday for topic in topics] or grounded or terms.search_phrases(issue, [])
        mappings = [{"everyday": topic.everyday, "legal": topic.legal, "source": "workplace"}
                    for topic in topics]
        mappings.extend(terms.linked_terms(api, everyday))
        legal = list(dict.fromkeys([*(mapping["legal"] for mapping in mappings), *grounded]))
        smart_query = everyday[0] if topics or grounded else " ".join(everyday)
        for item, score in _official_candidates(api, smart_query, legal).items():
            scores.setdefault(item, score)
        for priority, topic in enumerate(topics):
            for order, key in enumerate(terms.topic_articles(topic)):
                item = (topic.law, statutes.article_label(key))
                scores[item] = max(scores.get(item, 0), max(34, 66 - priority - order * 7))
        for match in workplace_matches:
            for order, target in enumerate(match["law_targets"]):
                item = (target["law"], target["article"])
                scores[item] = max(scores.get(item, 0), 62 - order)
        if calculation_plan:
            contract = calculation_plan["standard_contract"]
            if contract:
                scores[(contract["law"], contract["article"])] = 90
            for calculation in calculation_plan["calculations"]:
                for order, target in enumerate(calculation["law_targets"]):
                    item = (target["law"], target["article"])
                    score = 75 if order == 0 else 63 - order * 3
                    scores[item] = max(scores.get(item, 0), score)
    names = list(dict.fromkeys(name for name, _ in scores)) or [terms.LABOR]
    articles = []
    keywords = legal or terms.search_phrases(issue, [])
    for name in names:
        try:
            matches = statutes.law_articles(api, name, as_of)
        except drf.LawAPIError as error:
            api.warnings.append(str(error))
            continue
        for article in matches:
            score = scores.get((name, article["article"]), 0)
            if not scores:
                title = terms.compact(article["title"])
                score = sum(6 for word in keywords if terms.compact(word) in title)
            if score:
                articles.append((score, article))
    ordered = [article for _, article in sorted(articles, key=lambda pair: -pair[0])]
    return ordered[:limit], mappings


def search_law_articles(
    issue: str,
    reference_date: str,
    categories: list[str] | None = None,
    limit: int = 8,
    *,
    include_cases: bool = False,
) -> dict[str, Any]:
    missing = [key for key, value in (("issue", issue), ("reference_date", reference_date))
               if not isinstance(value, str) or not value.strip()]
    if missing:
        return drf.response("missing_input", missing=missing)
    as_of = drf.api_date(reference_date.strip())
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", reference_date.strip()) or not as_of:
        return drf.response("error", error="reference_date는 유효한 YYYY-MM-DD 날짜여야 합니다.")
    if type(limit) is not int or not 1 <= limit <= 100:
        return drf.response("error", error="limit는 1~100 사이의 정수여야 합니다.")
    citations, document_clauses = references.split_question_references(issue)
    hits = [(law, article) for law, article, _ in citations]
    supported, unsupported = references.split_article_scope(hits)
    reference_date = as_of.isoformat()
    document_data = {"document_clauses": document_clauses} if document_clauses else {}
    explicit = dict.fromkeys(supported, 100)
    workplace = retrieval.retrieve_workplace_context(issue, reference_date, explicit)
    matches = workplace["matches"]
    natural_matches = [match for match in matches if match["law_targets"] and
                       (match["expressions"] or match["matched_terms"])]
    topics = terms.matched_topics(issue, categories)
    if unsupported and not supported and not (topics or matches):
        return drf.response("empty", data={"articles": [], "term_mappings": [], "reference_date": reference_date,
                                           "unsupported_references": unsupported, **document_data})
    plan = analytics.plan_calculations(issue, reference_date, explicit, matches)
    plan_data = {**document_data, "reference_date": reference_date}
    if plan:
        plan_data["analytics_plan"] = plan
    if unsupported:
        plan_data["unsupported_references"] = unsupported
    if matches:
        plan_data["retrieval_context"] = workplace
    if (matches and not explicit and not natural_matches and not topics
            and (not plan or all(not item["law_targets"] for item in plan["calculations"]))):
        plan_data["issue_links"] = issue_links.build_issue_links(issue, categories, citations, document_clauses,
                                                                 matches, [], plan)
        return drf.response("empty", data={"articles": [], "term_mappings": [], **plan_data})
    try:
        api = drf.LawAPI()
        articles, mappings = _find_articles(api, issue, as_of, limit, explicit, plan, topics, natural_matches)
    except drf.LawAPIError as error:
        plan_data["issue_links"] = issue_links.build_issue_links(issue, categories, citations, document_clauses,
                                                                 matches, [], plan)
        return drf.response("error", data=plan_data, error=str(error))
    sources = [statutes.ArticleSource.model_validate(article).model_dump() for article in articles]
    groups = issue_links.build_issue_links(issue, categories, citations, document_clauses, matches, sources, plan)
    if include_cases:
        issue_links.attach_cases(api, groups)
    data = {"articles": articles, "term_mappings": mappings, "issue_links": groups, **plan_data}
    return api.result(articles, data, sources)
