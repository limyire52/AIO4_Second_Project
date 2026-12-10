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
scope = import_module("2_data_search.scope_guard")
ranking = import_module("2_data_search.article_ranking")
semantic = import_module("2_data_search.semantic_retrieval")

# 순위 감점 규칙: 여러 현장 표현 자료가 동시에 매칭되면 더 구체적으로 매칭된(긴 별칭) 자료의
# 조문을 한 단계씩 앞세운다. 평가에서 규칙의 효과를 비교할 수 있도록 모듈 수준에서 끌 수 있다.
SPECIFICITY_RANK = True

# 근거 강도 사다리. 한 조문이 여러 근거로 후보에 오르면 점수가 큰 근거가 이긴다.
# 근거의 성격이 다르면 10점 폭의 밴드를 하나씩 차지하고, 같은 성격 안에서 조문 순서를 가를 때는
# 2점을 쓴다. 밴드 바닥은 다음 밴드의 천장보다 2점 높게 두어 두 근거가 같은 점수로 섞이지 않는다.
#
#   100        질문이 조문 번호를 직접 지정한 경우(가장 확실한 근거)
#    90        표준계약서 조항(문서가 지정한 조문이라 질문 인용보다 한 단계 약하다)
#    80 ~ 72   현장 표현이 자료 별칭에 직접 매칭된 조문(첫 조문부터 2점씩 내려간다)
#    70 ~ 66   두 개념 조합(표현 하나에 기대지 않는 보조 근거라 별칭 매칭보다 한 단계 약하다)
#    60 ~ 52   검색어만 스친 자료(별칭이 아니라 검색어로만 닿았으므로 조합보다 한 단계 약하다)
#    50 ~ 34   쟁점 사전(현장 표현·자료 없이 분야만 맞춘 기본 후보)
#    30 ~ 26   계산 계획의 기본 조문(계산 준비용이므로 쟁점·표현 근거보다 낮게 둔다)
#    24 ~ 12   법제처 검색이 돌려준 공식 후보(다른 근거가 없을 때만 쓰는 마지막 후보)
SCORE_EXPLICIT = 100            # 질문이 조문을 직접 인용
SCORE_CONTRACT = 90             # 표준계약서가 지정한 조항
SCORE_ALIAS = 80                # 현장 표현이 자료 별칭에 직접 매칭
SCORE_ALIAS_FLOOR = 72
SCORE_COMBINATION = 70          # 두 개념 조합
SCORE_COMBINATION_FLOOR = 66
SCORE_KEYWORD = 60              # 검색어만 스친 자료
SCORE_KEYWORD_FLOOR = 52
SCORE_TOPIC = 50                # 쟁점 사전
SCORE_TOPIC_FLOOR = 34
SCORE_CALCULATION = 30          # 계산 계획의 기본 조문
SCORE_CALCULATION_FLOOR = 26
SCORE_OFFICIAL_TOP = 24         # 법제처 검색 공식 후보
SCORE_OFFICIAL_FLOOR = 12
SCORE_STEP = 2                  # 같은 밴드 안 조문 순서 간격
TOPIC_STEP = 7                  # 쟁점 우선순위·조문 순서 간격(쟁점끼리 서로 다른 조문을 가리킬 때)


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
                scores[item] = max(scores.get(item, 0),
                                   max(SCORE_OFFICIAL_FLOOR, SCORE_OFFICIAL_TOP - index))
    return scores


def _find_articles(api, issue, as_of, limit, explicit, calculation_plan, topics, workplace_matches,
                   *, document_clauses=()):
    name_only = next((name for name in terms.LABOR_LAWS
                      if terms.compact(issue.strip(" 「」")) == terms.compact(name)), None)
    if name_only:
        return statutes.law_articles(api, name_only, as_of)[:limit], []
    scores = explicit.copy()
    default_contract = None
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
                scores[item] = max(scores.get(item, 0),
                                   max(SCORE_TOPIC_FLOOR,
                                       SCORE_TOPIC - priority - order * TOPIC_STEP))
        # 두 개념이 함께 나오는 질문은 조문 조합으로도 받쳐 준다(표현 하나에 기대지 않는다).
        for index, (law, article) in enumerate(terms.combination_articles(issue)):
            item = (law, f"제{article}조")
            scores[item] = max(scores.get(item, 0),
                               max(SCORE_COMBINATION_FLOOR, SCORE_COMBINATION - SCORE_STEP * index))
        # 낱말 하나가 아니라 여러 낱말의 결합으로만 성립하는 구조 신호도 같은 보조 근거로 받쳐 준다.
        for index, (law, article) in enumerate(terms.structural_articles(issue)):
            item = (law, article)
            scores[item] = max(scores.get(item, 0),
                               max(SCORE_COMBINATION_FLOOR, SCORE_COMBINATION - SCORE_STEP * index))
        # 질문에서 매칭된 표현·확인 질문이 가리키는 조문을 계산 계획의 기본값보다 앞세운다.
        # match는 구체적으로 매칭된 순서이므로, 뒤 순위 자료의 조문은 한 단계씩 낮춰 서로의 순서를 가른다.
        # 검색어만 스친 자료는 별칭 매칭 밴드가 아니라 한 밴드 아래(SCORE_KEYWORD)에서 시작한다.
        for index, match in enumerate(workplace_matches):
            top, floor = ((SCORE_ALIAS, SCORE_ALIAS_FLOOR) if match["expressions"]
                          else (SCORE_KEYWORD, SCORE_KEYWORD_FLOOR))
            for order, target in enumerate(match["law_targets"]):
                item = (target["law"], target["article"])
                step = SCORE_STEP * (order + 2 * index) if SPECIFICITY_RANK else SCORE_STEP * order
                scores[item] = max(scores.get(item, 0), max(floor, top - step))
        if calculation_plan:
            contract = calculation_plan["standard_contract"]
            if contract:
                key = contract["law"], contract["article"]
                # The analytics template may be attached on any mention of a contract.
                # Without a cited clause or other concrete signal, the template is provisional.
                if not document_clauses and max(scores.values(), default=0) <= SCORE_OFFICIAL_TOP:
                    default_contract = key
                scores[key] = max(scores.get(key, 0), SCORE_CONTRACT)
            # 계산 계획의 조문은 계산 준비용 기본값이므로 쟁점·표현 근거보다 낮게 둔다.
            for calculation in calculation_plan["calculations"]:
                for order, target in enumerate(calculation["law_targets"]):
                    item = (target["law"], target["article"])
                    scores[item] = max(scores.get(item, 0),
                                       max(SCORE_CALCULATION_FLOOR,
                                           SCORE_CALCULATION - SCORE_STEP * order))
    return _resolve_candidates(api, issue, as_of, limit, scores, default_contract=default_contract), mappings


def _resolve_candidates(api, issue, as_of, limit, scores, *, default_contract=None):
    # Preserve explicit and curated evidence. Expand the corpus for weaker queries.
    weak = max(scores.values(), default=0) <= SCORE_OFFICIAL_TOP
    encoder = semantic.configured_encoder() if weak or default_contract else None
    names = list(dict.fromkeys(name for name, _ in scores))
    if weak and encoder is not None:
        names = terms.LABOR_LAWS
    elif weak and terms.LABOR not in names:
        names.append(terms.LABOR)
    articles = []
    for name in names:
        try:
            articles.extend((scores.get((name, article["article"]), 0), article)
                            for article in statutes.law_articles(api, name, as_of))
        except drf.LawAPIError as error:
            api.warnings.append(str(error))
    if weak:
        return ranking.rank_ungrounded(issue, articles, encoder, reference_date=as_of.isoformat())[:limit]
    ordered = [article for score, article in sorted(articles, key=lambda pair: -pair[0]) if score]
    if default_contract and encoder:
        alternative = ranking.preferred_contract_article(
            issue, encoder, as_of.isoformat(), [article for _, article in articles], default_contract)
        if alternative is not None:
            ordered = [alternative] + [article for article in ordered if article != alternative]
    return ordered[:limit]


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
    explicit = dict.fromkeys(supported, SCORE_EXPLICIT)
    workplace = retrieval.retrieve_workplace_context(issue, reference_date, explicit)
    matches = workplace["matches"]
    natural_matches = [match for match in matches if match["law_targets"] and
                       (match["expressions"] or match["matched_terms"])]
    topics = terms.matched_topics(issue, categories)
    # 지원 법령 범위 밖 질문은 조회하지 않고 안내만 반환한다(M1·M4는 empty로 처리).
    excluded = scope.excluded(issue, supported, unsupported, topics, matches)
    if excluded:
        out_data = {"articles": [], "term_mappings": [], "reference_date": reference_date,
                    "out_of_scope": excluded, **document_data}
        if unsupported:
            out_data["unsupported_references"] = unsupported
        return drf.response("empty", data=out_data)
    plan = analytics.plan_calculations(issue, reference_date, explicit, matches, document_clauses=document_clauses)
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
        articles, mappings = _find_articles(api, issue, as_of, limit, explicit, plan, topics, natural_matches,
                                            document_clauses=document_clauses)
    except drf.LawAPIError as error:
        plan_data["issue_links"] = issue_links.build_issue_links(issue, categories, citations, document_clauses,
                                                                 matches, [], plan)
        return drf.response("error", data=plan_data, error=str(error))
    sources = [statutes.ArticleSource.model_validate(article).model_dump() for article in articles]
    groups = issue_links.build_issue_links(issue, categories, citations, document_clauses, matches, sources, plan)
    if include_cases:
        issue_links.attach_cases(api, groups, reference_date)
    data = {"articles": articles, "term_mappings": mappings, "issue_links": groups, **plan_data}
    return api.result(articles, data, sources)
