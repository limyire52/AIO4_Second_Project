"""Rank date-verified statutes by their titles and text when curated evidence is weak."""
from __future__ import annotations

import logging
import re
import unicodedata
from collections import Counter, defaultdict
from math import log

from . import semantic_reranking, semantic_retrieval
from .labor_terms import compact

logger = logging.getLogger(__name__)
_WORD = re.compile(r"[가-힣]{2,}")
_CITATION = re.compile(r"제\s*\d+\s*(?:조|항|호|목)(?:의\s*\d+)?")
_REPEALED = re.compile(r"^제\s*\d+\s*조(?:의\s*\d+)?\s*삭제(?:\s*<[^>]+>)?\s*$")
_ENFORCEMENT = {"벌칙", "과태료", "양벌규정"}


def _words(text: str) -> list[str]:
    return _WORD.findall(unicodedata.normalize("NFKC", _CITATION.sub(" ", text)))


def _features(words: list[str]) -> Counter:
    return Counter(word[index:index + width] for word in words
                   for width in (2, 3) for index in range(len(word) - width + 1))


def article_relevance(query: str, articles: list[dict]) -> list[float]:
    """Return lexical relevance in corpus order using Korean character n-grams.

    Use length-normalized text scores and boost matching titles. Require overlap
    across two query words so a single common substring cannot start retrieval.
    """
    words = list(dict.fromkeys(_words(query)))
    features = [_features([word]).keys() for word in words]
    query_features = set().union(*features)
    if not query_features or not articles:
        return [0.0] * len(articles)

    bodies = [_features(_words(article["text"])) for article in articles]
    titles = [_features(_words(article["title"])) for article in articles]
    lengths = [sum(body.values()) for body in bodies]
    mean_length = sum(lengths) / len(lengths) or 1
    frequency = Counter(feature for body, title in zip(bodies, titles)
                        for feature in query_features & (body.keys() | title.keys()))
    weights = {feature: log((len(articles) + 1) / (count + 0.5))
               for feature, count in frequency.items()}

    scores = []
    for article, body, title, length in zip(articles, bodies, titles, lengths):
        matches = body.keys() | title.keys()
        if sum(bool(group & matches) for group in features) < 2:
            if len(words) == 1 and words == _words(article["title"]):
                scores.append(sum(weights[feature] for feature in sorted(query_features & title.keys())))
                continue
            scores.append(0.0)
            continue
        length_factor = 0.5 + 0.5 * length / mean_length
        score = sum(weights[feature] * (body[feature] / (body[feature] + length_factor)
                                       + 1.5 * bool(title[feature]))
                    for feature in sorted(query_features & matches))
        scores.append(score)
    return scores


def _corroborated_article(order, candidates, lexical_scores) -> int | None:
    """Find the strongest article with API, body, and same-law topic evidence."""
    title_frequency = defaultdict(Counter)
    for api_score, article in candidates:
        if api_score:
            title_frequency[article["law"]].update(_features(_words(article["title"])).keys())
    for index in order:
        api_score, article = candidates[index]
        words = _words(article["title"])
        if api_score and lexical_scores[index] and "".join(words) not in _ENFORCEMENT and any(
            title_frequency[article["law"]][feature] >= 3
            for feature in _features(words)
        ):
            return index
    return None


def _reference_boost(topic: float, guide: float, similarity: float) -> float:
    # Agreement between the two reference collections supplies a small extra vote.
    return 0.8 * max(0.0, topic - similarity, guide - similarity) + 0.02 * min(topic, guide)


def _reference_adjustment(query, encoder, reference_date, articles, similarities) -> list[float]:
    if similarities is None or reference_date is None:
        return [0.0] * len(articles)
    try:
        topics, guides = semantic_retrieval.reference_support(encoder, query, reference_date)
    except Exception as error:
        logger.warning("M2 참고 자료 비교를 건너뜁니다 (%s).", type(error).__name__)
        return [0.0] * len(articles)

    adjustments = []
    for article, similarity in zip(articles, similarities):
        key = article["law"], article["article"]
        topic, guide = topics.get(key, 0.0), guides.get(key, 0.0)
        adjustments.append(_reference_boost(topic, guide, similarity))
    return adjustments


def preferred_contract_article(query, encoder, reference_date, articles, default) -> dict | None:
    """Promote an independently supported provision over a generic form recommendation."""
    try:
        topics, guides = semantic_retrieval.reference_support(encoder, query, reference_date)
        alternatives = topics.keys() & guides.keys()
        candidates = [article for article in articles if article["law"] == default[0]
                      and not _REPEALED.fullmatch(article["text"].strip())
                      and ((article["law"], article["article"]) in alternatives or article["article"] == default[1])]
        if len(candidates) < 2:
            return None
        similarities = semantic_retrieval.semantic_relevance(encoder, query, candidates)
    except Exception as error:
        logger.warning("M2 기본 계약서 조문 비교를 건너뜁니다 (%s).", type(error).__name__)
        return None

    scored = []
    for article, similarity in zip(candidates, similarities):
        key = article["law"], article["article"]
        scored.append((similarity + _reference_boost(topics.get(key, 0.0), guides.get(key, 0.0), similarity),
                       article))
    baseline = next((score for score, article in scored if article["article"] == default[1]), None)
    score, article = max(scored, key=lambda pair: pair[0])
    return article if baseline is not None and score >= baseline + 0.02 else None


def _reserve_evidence(order, base_order, candidates, guide_candidate) -> None:
    if guide_candidate is not None:
        index, position = guide_candidate, 2
    elif (len(base_order) >= 2 and not candidates[base_order[0]][0]
          and candidates[base_order[1]][0]):
        # Preserve the directly ranked official alternative when guidance is diffuse.
        index, position = base_order[1], 1
    else:
        return
    if index in order[:3]:
        return
    if index in order:
        order.remove(index)
    order.insert(position, index)


def _first_place_candidate(order, base_order, candidates, lexical_scores, evidence) -> int | None:
    """Choose a better-supported lead from inside the already selected top three."""
    top = order[:3]
    scores = evidence.article_scores
    if len(top) < 2 or any(index not in scores for index in top):
        return None
    current = top[0]
    law = candidates[current][1]["law"]
    focused = evidence.guide_candidate
    if focused is not None:
        if (focused in top[1:] and candidates[focused][1]["law"] == law
                and (current not in evidence.guide_provisions or scores[focused] - scores[current] >= 0.5)):
            return focused
        return None

    # Keep the lead when it has independent support from the official search or the text.
    if candidates[current][0] or lexical_scores[current]:
        return None
    if len(base_order) >= 2 and base_order[0] == current:
        direct = base_order[1]
        if (direct in top[1:] and candidates[direct][0] and candidates[direct][1]["law"] == law
                and scores[direct] >= scores[current] - 1.0):
            return direct

    best, runner_up = sorted(top, key=scores.__getitem__, reverse=True)[:2]
    if best != current and candidates[best][1]["law"] == law and scores[best] - scores[runner_up] >= 1.5:
        return best
    return None


def _disambiguate_shared_title(query, order, articles, article_scores) -> int | None:
    """Resolve duplicate headings using a distinct title and competitive full text."""
    top = order[:3]
    if len(top) != 3 or any(index not in article_scores for index in top):
        return None
    first, second, alternative = (articles[index] for index in top)
    titles = [first["title"], second["title"], alternative["title"]]
    common, other, distinct = map(compact, titles)
    if (not common or common != other or not distinct or distinct == common
            or len({first["law"], second["law"], alternative["law"]}) != 1):
        return None
    if article_scores[top[2]] < max(article_scores[index] for index in top[:2]) - 1.5:
        return None
    scores = semantic_reranking.title_scores(query, titles)
    if len(scores) == 3 and scores[2] - max(scores[:2]) >= 1.0:
        return top[2]
    return None


def rank_ungrounded(query, candidates, encoder=None, *, reference_date=None) -> list[dict]:
    candidates = [(score, article) for score, article in candidates
                  if not _REPEALED.fullmatch(article["text"].strip())]
    if not candidates:
        return []
    articles = [article for _, article in candidates]
    lexical_scores = article_relevance(query, articles)
    similarities = None
    if encoder is not None:
        try:
            similarities = semantic_retrieval.semantic_relevance(encoder, query, articles)
        except Exception as error:
            logger.warning("M2 의미 검색을 사용할 수 없어 조문 전문 검색을 사용합니다 (%s).",
                           type(error).__name__)
    compact_query = "".join(_words(query))
    enforcement_requested = any(word in compact_query for word in _ENFORCEMENT)
    highest_official_score = max((score for score, _ in candidates), default=0) or 1
    adjustments = _reference_adjustment(query, encoder, reference_date, articles, similarities)
    ranked = []
    supported_only = []
    for index, ((api_score, article), lexical) in enumerate(zip(candidates, lexical_scores)):
        similarity = similarities[index] if similarities is not None else 0.0
        if not api_score and not lexical and similarity < 0.80:
            if adjustments[index]:
                supported_only.append((similarity, index))
            continue
        official = api_score / highest_official_score
        lexical = lexical / (lexical + 3)
        score = (similarity + 0.025 * lexical + 0.012 * official if similarities is not None
                 else lexical + 0.25 * official)
        if not enforcement_requested and "".join(_words(article["title"])) in _ENFORCEMENT:
            score *= 0.95 if similarities is not None else 0.65
        ranked.append((score, index))
    order = [index for _, index in sorted(ranked, key=lambda pair: -pair[0])]
    corroborated = None
    if similarities is not None and order:
        leader = order[0]
        if not candidates[leader][0] and not lexical_scores[leader]:
            # A model-only match in another law should not displace an article
            # supported by the question text and a coherent official result set.
            corroborated = _corroborated_article(order, candidates, lexical_scores)
            if corroborated is not None and articles[corroborated]["law"] == articles[leader]["law"]:
                corroborated = None
    if similarities is not None and reference_date is not None:
        scores = {index: value + adjustments[index] for value, index in (*ranked, *supported_only)}
        support_order = sorted(scores, key=lambda index: -scores[index])
        evidence = semantic_reranking.rerank_evidence(query, reference_date, candidates, order, support_order)
        for index, adjustment in evidence.adjustments.items():
            if index in scores or adjustment > 0:
                scores[index] = scores.get(index, similarities[index]) + adjustment
        base_order = order
        order = sorted(scores, key=lambda index: -scores[index])
        if corroborated is None:
            _reserve_evidence(order, base_order, candidates, evidence.guide_candidate)
            preferred = _first_place_candidate(order, base_order, candidates, lexical_scores, evidence)
            if preferred is None and evidence.guide_candidate is None:
                preferred = _disambiguate_shared_title(query, order, articles, evidence.article_scores)
            if preferred is not None:
                order.remove(preferred)
                order.insert(0, preferred)
    if corroborated is not None:
        order.remove(corroborated)
        order.insert(0, corroborated)
    return [articles[index] for index in order]
