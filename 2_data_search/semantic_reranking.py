"""Optional local query-passage reranking for date-verified provisions."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from functools import lru_cache
from math import sqrt
from pathlib import Path
from statistics import median
from threading import Lock

from .labor_terms import compact
from .semantic_retrieval import OnnxTextModel, article_body
from .workplace_retrieval import semantic_guides

logger = logging.getLogger(__name__)
_MODEL_ENV = "M2_RERANKER_MODEL_DIR"
_BASE_SHORTLIST = 16
_MAX_SHORTLIST = 60
_MODEL_LOCK = Lock()
_GUIDE_MIN_SCORE = -5.0
_GUIDE_MIN_LEAD = 1.0
_ARTICLE_SCORE_WINDOW = 1.5
_LINKED_SCORE_WINDOW = 0.75


@dataclass(frozen=True)
class RerankEvidence:
    adjustments: dict[int, float] = field(default_factory=dict)
    guide_candidate: int | None = None
    article_scores: dict[int, float] = field(default_factory=dict)
    guide_provisions: frozenset[int] = frozenset()


class Reranker(OnnxTextModel):
    def __init__(self, model_dir: Path):
        super().__init__(model_dir, max_length=256)

    def score(self, query: str, passages: list[str]) -> list[float]:
        pairs = [(query, passage) for passage in passages]
        return [float(logit) for logits, _ in self.batches(pairs, "logits") for logit in logits.ravel()]


@lru_cache(maxsize=1)
def _model(model_dir: Path) -> Reranker | None:
    try:
        return Reranker(model_dir)
    except Exception as error:
        logger.warning("M2 재순위 모델을 열지 못했습니다 (%s).", type(error).__name__)
        return None


def _guide_matches(model, query, reference_date):
    guides = semantic_guides(reference_date)
    if not guides:
        return [], {}, ("", ())
    scores = model.score(query, [passage for passage, _ in guides])
    center = median(scores)
    strongest = sorted(zip(scores, guides), key=lambda pair: -pair[0])
    related = [key for _, (_, targets) in strongest[:6] for key in targets]
    scores_by_article = {}
    for score, (_, targets) in strongest[:4]:
        vote = max(0.0, score - center) / sqrt(len(targets))
        for key in targets:
            scores_by_article[key] = max(vote, scores_by_article.get(key, 0.0))
    strongest_score, (strongest_passage, strongest_targets) = strongest[0]
    focused = ((strongest_passage.partition(". ")[0], strongest_targets)
               if len(strongest) > 1 and strongest_score >= _GUIDE_MIN_SCORE
               and strongest_score - strongest[1][0] >= _GUIDE_MIN_LEAD else ("", ()))
    return related, scores_by_article, focused


def _guide_candidate(focused, indices, article_scores, article_titles) -> int | None:
    """Require the best matching guide and a competitive article passage to agree."""
    guide_title, targets = focused
    scores = [(article_scores[i], i) for key in targets
              if (i := indices.get(key)) in article_scores]
    if not scores:
        return None
    score_floor = max(max(article_scores.values()) - _ARTICLE_SCORE_WINDOW,
                      max(score for score, _ in scores) - _LINKED_SCORE_WINDOW)
    competing = [(score, i) for score, i in scores if score >= score_floor]
    if not competing:
        return None
    # Close matches can share a guide. Break the tie with the guide's actual subject.
    guide_name = compact(guide_title)

    def affinity(pair):
        score, index = pair
        overlap = SequenceMatcher(None, guide_name, compact(article_titles[index]), autojunk=False)
        return max(0, overlap.find_longest_match().size - 1), score

    return max(competing, key=affinity)[1]


def _score_candidates(model, query, reference_date, candidates, base_order, support_order):
    guide_targets, guide_scores, focused = _guide_matches(model, query, reference_date)
    articles = [article for _, article in candidates]
    indices = {(article["law"], article["article"]): i for i, article in enumerate(articles)}
    shortlist = dict.fromkeys((*base_order[:_BASE_SHORTLIST],
                               *(indices[key] for key in guide_targets if key in indices),
                               *support_order[:_BASE_SHORTLIST],
                               *(i for i in base_order if candidates[i][0])))
    selected = list(shortlist)[:_MAX_SHORTLIST]
    if not selected:
        return RerankEvidence()
    passages = [f"{articles[i]['title']}. {article_body(articles[i]['text'])}" for i in selected]
    scores = model.score(query, passages)
    center = median(scores)
    adjustments = {
        i: max(-0.04, min(0.04, 0.01 * (score - center))) +
        0.006 * guide_scores.get((articles[i]["law"], articles[i]["article"]), 0.0)
        for i, score in zip(selected, scores)
    }
    article_scores = dict(zip(selected, scores))
    guide_candidate = _guide_candidate(focused, indices, article_scores, [article["title"] for article in articles])
    return RerankEvidence(adjustments, guide_candidate, article_scores,
                          frozenset(indices[key] for key in focused[1] if key in indices))


def _configured_model() -> Reranker | None:
    model_dir = os.environ.get(_MODEL_ENV)
    if not model_dir:
        return None
    with _MODEL_LOCK:
        return _model(Path(model_dir).resolve())


def title_scores(query: str, titles: list[str]) -> list[float]:
    model = _configured_model()
    if model is None:
        return []
    try:
        return model.score(query, titles)
    except Exception as error:
        logger.warning("M2 조문 제목 비교를 건너뜁니다 (%s).", type(error).__name__)
        return []


def rerank_evidence(query, reference_date, candidates, base_order, support_order) -> RerankEvidence:
    model = _configured_model()
    if model is None:
        return RerankEvidence()
    try:
        return _score_candidates(model, query, reference_date, candidates, base_order, support_order)
    except Exception as error:
        logger.warning("M2 재순위를 건너뜁니다 (%s).", type(error).__name__)
        return RerankEvidence()
