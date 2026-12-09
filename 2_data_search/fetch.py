"""M2 조문 전문·대법원 판례·고용노동부 해석례 조회."""
from __future__ import annotations

import re
import unicodedata
from datetime import date
from importlib import import_module
from typing import Any
from urllib.parse import quote

terms = import_module("2_data_search.labor_terms")
statutes = import_module("2_data_search.statutes")
drf = import_module("2_data_search.law_api")
retrieval = import_module("2_data_search.workplace_retrieval")
article_refs = import_module("2_data_search.article_references")
scope = import_module("2_data_search.scope_guard")

CASE_NUMBER = re.compile(r"\b\d{2,4}[가-힣]{1,3}\d{1,8}\b")
CASE_TARGETS = {
    "prec": ("판례일련번호", "사건번호", "사건명", "참조조문", ("판결요지", "판시사항"), "판례"),
    "moelCgmExpc": ("법령해석일련번호", "안건번호", "안건명", "관련법령", ("회답", "질의요지"), "행정해석"),
}
_PRECEDENT_TOPICS = {(terms.LABOR, "제76조의2"): "직장 내 괴롭힘"}
_ARTICLE_LABEL = r"제\s*\d{1,4}\s*(?:조(?:\s*의\s*\d{1,2})?|의\s*\d{1,2}\s*조)"
_LAW_NAME = r"「[^」]+」|근로\s*기준\s*법(?:\s*시행\s*(?:령|규칙))?"
_RENUMBERED = re.compile(
    rf"(?:(?P<old_law>{_LAW_NAME})\s*)?(?P<old>{_ARTICLE_LABEL})"
    rf"\s*(?:제\s*\d+\s*항\s*)?[\[(]\s*현(?:행)?\s*"
    rf"(?:(?P<new_law>{_LAW_NAME})\s*)?(?P<new>{_ARTICLE_LABEL})"
    rf"\s*(?:제\s*\d+\s*항\s*)?[\])]"
)
_CURRENT_ARTICLE = re.compile(rf"(?<!\w)현(?:행)?\s*(?P<ref>(?:{_LAW_NAME})\s*{_ARTICLE_LABEL})")


def _case_date(value) -> date | None:
    digits = re.sub(r"[^0-9]", "", value or "")
    if len(digits) != 8:
        return None
    try:
        return date(int(digits[:4]), int(digits[4:6]), int(digits[6:]))
    except ValueError:
        return None


def fetch_law_article(law_name: str, article_no: str) -> dict[str, Any]:
    missing = [key for key, value in (("law_name", law_name), ("article_no", article_no))
               if not isinstance(value, str) or not value.strip()]
    if missing:
        return drf.response("missing_input", missing=missing)
    compact_article = terms.compact(article_no)
    paragraph = re.search(r"제([0-9]{1,3})항$", compact_article)
    article_text = compact_article[:paragraph.start()] if paragraph else compact_article
    if re.fullmatch(r"제?[0-9]{1,4}", article_text):
        key = (int(article_text.removeprefix("제")), 0)
    else:
        full_article = article_text if article_text.startswith("제") else "제" + article_text
        key = statutes.article_key(full_article)
    if key is None:
        return drf.response("error", error="article_no에는 제56조, 제76조의2 또는 제56조 제1항처럼 입력하세요.")
    try:
        api = drf.LawAPI()
        articles = statutes.law_articles(api, law_name.strip(), drf.today_in_korea(), key,
                                        paragraph[1] if paragraph else "")
    except drf.LawAPIError as error:
        return drf.response("error", error=str(error))
    if not articles:
        return drf.response("empty")
    source = statutes.ArticleSource.model_validate(articles[0]).model_dump()
    return drf.response("success", articles[0], [source])


def _case_queries(api, query, explicit, topics, workplace):
    workplace_targets = [(row["law_targets"][0]["law"], row["law_targets"][0]["article"])
                         for row in workplace if row["law_targets"]]
    if explicit or any(target in _PRECEDENT_TOPICS for target in workplace_targets):
        targets = [*explicit]
        targets.extend(workplace_targets)
        targets.extend((topic.law, statutes.article_label(terms.topic_articles(topic)[0])) for topic in topics)
        return [(article, law) for law, article in list(dict.fromkeys(targets))[:3]]
    law_names = [name for name in sorted(terms.LABOR_LAWS, key=len, reverse=True)
                 if terms.compact(name) in terms.compact(query)]
    law = law_names[0] if law_names else None
    topic_laws = {topic.law for topic in topics}
    if not topic_laws and law:
        topic_laws.add(law)
    legal_context = [match for match in workplace if match["law_targets"]]
    if workplace and not legal_context and not topics:
        return []
    grounded = [term for match in legal_context for term in match["search_terms"]]
    phrases = list(dict.fromkeys([*(topic.legal for topic in topics), *grounded]))
    if not phrases:
        phrases = terms.search_phrases(query, topics)
    everyday = [topic.everyday for topic in topics] or phrases
    mappings = terms.linked_terms(api, everyday)
    legal = list(dict.fromkeys([*phrases, *(entry["legal"] for entry in mappings)]))
    default_law = next(iter(topic_laws)) if len(topic_laws) == 1 else terms.LABOR
    term_laws = {topic.legal: topic.law for topic in topics}
    for match in legal_context:
        for term in match["search_terms"]:
            term_laws.setdefault(term, match["law_targets"][0]["law"])
    return [(term, term_laws.get(term, default_law)) for term in legal[:3]]


def _case_lists(api, target, queries, limit, case_number):
    id_field = CASE_TARGETS[target][0]
    if case_number:
        root = api.optional(target, nb=case_number, org="400201", display=limit)
        return [(record, None) for record in drf.rows(root, id_field)]
    pages = []
    for keyword, law in queries:
        params = {"org": "400201"} if target == "prec" else {}
        query = f'"{law} {keyword}"' if statutes.ARTICLE_PATTERN.fullmatch(keyword) else keyword
        root = api.optional(target, query=query, search=2, display=limit, **params)
        pages.append([(record, (keyword, law)) for record in drf.rows(root, id_field)])
        topic = _PRECEDENT_TOPICS.get((law, keyword)) if target == "prec" else None
        if topic:
            root = api.optional(target, query=f'"{topic}"', search=2, display=max(limit, 5), **params)
            pages.append([(record, (keyword, law)) for record in drf.rows(root, id_field)])
    # 여러 쟁점이 있으면 첫 번째 쟁점의 결과만으로 목록이 채워지지 않게 한다.
    return [page[index] for index in range(max(map(len, pages), default=0)) for page in pages if index < len(page)]


def _case_item(api, target, record, matched_query, topics):
    id_field, number_field, title_field, references_field, excerpt_fields, kind = CASE_TARGETS[target]
    identifier = drf.field(record, id_field)
    number = drf.field(record, number_field)
    title = drf.field(record, title_field)
    if not (identifier.isdecimal() and title) or (target == "prec" and not number):
        warning = f"법제처 {kind} 목록에서 식별 정보를 확인할 수 없습니다."
        if warning not in api.warnings:
            api.warnings.append(warning)
        return None
    detail = api.optional(target, detail=True, ID=identifier)
    content = drf.field(detail, *excerpt_fields)
    official_refs = drf.field(detail, references_field)
    context = (title, *(drf.field(detail, field) for field in (*excerpt_fields, "판례내용", "이유", "질의요지")))
    citations, effectively_cited, historical_only = _case_article_references(official_refs, context)
    if matched_query and statutes.ARTICLE_PATTERN.fullmatch(matched_query[0]):
        article, law = matched_query
        topic = _PRECEDENT_TOPICS.get((law, article)) if target == "prec" else None
        # 판례 본문의 당사자 주장에만 등장하는 문구로는 주제 관련성을 인정하지 않는다.
        topic_in_summary = topic and any(terms.compact(topic) in terms.compact(value)
                                         for value in context[:1 + len(excerpt_fields)])
        if (law, article) not in effectively_cited and not topic_in_summary:
            return None
    if target == "prec":
        url = f"{drf.BASE_URL}/LSW/precInfoP.do?precSeq={identifier}"
    else:
        url = f"{drf.BASE_URL}/중앙부처1차해석/{quote(title, safe='')}"
        if number:
            url += f"/({quote(number, safe='')})"
    references = _related_articles(citations, topics, matched_query, historical_only)
    return {
        "case_no": number, "summary": statutes.excerpt(content or title), "url": url,
        "title": title, "source_type": kind, "related_articles": references,
        "date": drf.field(record, "선고일자", "해석일자") or None,
        "court": drf.field(record, "법원명", "해석기관명") or None,
        "summary_source": "official_excerpt" if content else "official_title",
    }


def _case_article_references(official_refs, context):
    """문서가 직접 밝힌 신·구 조문 대응을 현재 조문 기준으로 해석한다."""
    displaced, successors, stated_current = set(), set(), set()

    def current_reference(match):
        old_law = match["old_law"] or match["new_law"] or ""
        new_law = match["new_law"] or old_law
        replacement = f"{new_law} {match['new']}"
        displaced.update(article_refs.parse_article_references(f"{old_law} {match['old']}", default_law=None))
        successors.update(article_refs.parse_article_references(replacement, default_law=None))
        return replacement

    def parse(text, *, inherit=False):
        modernized = _RENUMBERED.sub(current_reference, unicodedata.normalize("NFKC", text))
        for match in _CURRENT_ARTICLE.finditer(modernized):
            stated_current.update(article_refs.parse_article_references(match["ref"], default_law=None))
        return article_refs.parse_article_references(
            modernized, default_law=None, inherit_unqualified=inherit,
        )

    official = parse(official_refs, inherit=True)
    mentioned = {citation for text in context for citation in parse(text)}
    current = successors | stated_current
    historical_only = displaced - current
    citations, _ = article_refs.split_article_scope(
        dict.fromkeys(ref for ref in [*official, *sorted(current)] if ref not in historical_only),
    )
    return citations, (set(citations) | mentioned) - historical_only, historical_only


def _related_articles(explicit, topics, matched_query, historical_only):
    cited = set(explicit)
    hints = [(topic.law, statutes.article_label(key))
             for topic in topics if matched_query and topic.legal == matched_query[0]
             for key in terms.topic_articles(topic)]
    if matched_query and statutes.ARTICLE_PATTERN.fullmatch(matched_query[0]):
        hints.append((matched_query[1], matched_query[0]))
    return [{"law": law, "article": article, "match": "citation" if (law, article) in cited else "topic"}
            for law, article in dict.fromkeys([*explicit, *hints]) if (law, article) not in historical_only]


def _collect_cases(api, target, queries, limit, topics, case_number="", reference_date=None):
    items = []
    seen = set()
    for record, matched_query in _case_lists(api, target, queries, limit, case_number):
        identifier = drf.field(record, CASE_TARGETS[target][0])
        if identifier in seen:
            continue
        item = _case_item(api, target, record, matched_query, topics)
        decided = _case_date(item["date"]) if item else None
        if decided and reference_date and decided > reference_date:
            continue  # 기준일 이후 결정은 그 날짜의 근거로 쓰지 않는다.
        if item:
            seen.add(identifier)
            items.append(item)
        if len(items) >= limit:
            break
    return items


def collect_article_cases(api, article_targets, limit, reference_date=None):
    as_of = drf.api_date(reference_date) if reference_date else None
    queries = [(article, law) for law, article in article_targets]
    return (_collect_cases(api, "prec", queries, limit, [], reference_date=as_of),
            _collect_cases(api, "moelCgmExpc", queries, limit, [], reference_date=as_of))


def search_precedents(query: str, limit: int = 5, reference_date: str | None = None) -> dict[str, Any]:
    if not isinstance(query, str) or not query.strip():
        return drf.response("missing_input", missing=["query"])
    if type(limit) is not int or not 1 <= limit <= 100:
        return drf.response("error", error="limit는 1~100 사이의 정수여야 합니다.")
    as_of = None
    if reference_date not in (None, ""):
        value = str(reference_date).strip()
        as_of = drf.api_date(value) if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value) else None
        if as_of is None:
            return drf.response("error", error="reference_date는 유효한 YYYY-MM-DD 날짜여야 합니다.")
    number = CASE_NUMBER.search(query)
    explicit, unsupported = article_refs.split_article_scope(article_refs.parse_article_references(query))
    scope_data = {"unsupported_references": unsupported} if unsupported else {}
    if as_of:
        scope_data["reference_date"] = as_of.isoformat()
    topics = [] if number else terms.matched_topics(query)
    workplace = [] if number else retrieval.retrieve_workplace_context(query)["matches"]
    # 조문 검색과 같은 기준으로 범위 밖 질문은 조회 없이 안내만 반환한다.
    excluded = scope.excluded(query, explicit, unsupported, topics, workplace)
    if excluded:
        return drf.response("empty", {"precedents": [], "administrative_cases": [],
                                     "out_of_scope": excluded, **scope_data})
    try:
        api = drf.LawAPI()
        if number:
            precedents = _collect_cases(api, "prec", [], limit, [], number[0], as_of)
            cases = []
        else:
            queries = _case_queries(api, query, explicit, topics, workplace)
            precedents = _collect_cases(api, "prec", queries, limit, topics, reference_date=as_of)
            cases = _collect_cases(api, "moelCgmExpc", queries, limit, topics, reference_date=as_of)
    except drf.LawAPIError as error:
        return drf.response("error", data=scope_data, error=str(error))
    found = precedents + cases
    data = {"precedents": precedents, "administrative_cases": cases, **scope_data}
    sources = [{key: item[key] for key in ("case_no", "url", "source_type")} for item in found]
    return api.result(found, data, sources)
