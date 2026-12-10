"""Optional local E5 retrieval over titles and provisions from the official API."""
from __future__ import annotations

import logging
import os
import re
from functools import lru_cache
from itertools import accumulate, groupby
from math import log2
from operator import itemgetter
from pathlib import Path
from threading import Lock

from . import labor_terms, statutes, workplace_retrieval

logger = logging.getLogger(__name__)
_MODEL_ENV = "M2_SEMANTIC_MODEL_DIR"
_ARTICLE_HEADING = re.compile(r"^제\s*\d+조(?:의\d+)?\s*(?:\([^\n)]*\))?\s*")
_BATCH_SIZE = 16
_PASSAGE_LENGTH = 420
_INDEX_LOCK = Lock()
_REFERENCE_LIMIT = 4


class OnnxTextModel:
    def __init__(self, model_dir: Path, max_length: int):
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        self.np = np
        self.tokenizer = Tokenizer.from_file(str(model_dir / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=max_length)
        self.tokenizer.enable_padding(pad_id=1, pad_token="<pad>")
        options = ort.SessionOptions()
        options.intra_op_num_threads = min(4, os.cpu_count() or 1)
        options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(model_dir / "model.onnx"), options,
                                            providers=["CPUExecutionProvider"])
        self.inputs = {item.name for item in self.session.get_inputs()}

    def batches(self, texts, output):
        np = self.np
        for offset in range(0, len(texts), _BATCH_SIZE):
            batch = self.tokenizer.encode_batch(texts[offset:offset + _BATCH_SIZE])
            mask = np.asarray([item.attention_mask for item in batch], dtype=np.int64)
            inputs = {
                "input_ids": np.asarray([item.ids for item in batch], dtype=np.int64),
                "attention_mask": mask,
                "token_type_ids": np.zeros_like(mask),
            }
            yield self.session.run([output], {name: inputs[name] for name in self.inputs})[0], mask


class Encoder(OnnxTextModel):
    def __init__(self, model_dir: Path):
        super().__init__(model_dir, max_length=192)

    def encode(self, texts: list[str]):
        np = self.np
        vectors = []
        for hidden, mask in self.batches(texts, "last_hidden_state"):
            pooled = (hidden * mask[:, :, None]).sum(axis=1) / mask.sum(axis=1, keepdims=True)
            vectors.append((pooled / np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True),
                                                1e-12)).astype(np.float32))
        return np.concatenate(vectors)


@lru_cache(maxsize=1)
def _encoder(model_dir: Path) -> Encoder | None:
    try:
        return Encoder(model_dir)
    except Exception as error:
        logger.warning("M2 조문 임베딩 모델을 열지 못했습니다 (%s).", type(error).__name__)
        return None


def configured_encoder() -> Encoder | None:
    # M1과 M2가 같은 로컬 ONNX 경로를 읽는다. 별도 다운로드나 유료 호출은 하지 않는다.
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)
    model_dir = os.environ.get(_MODEL_ENV)
    if not model_dir:
        return None
    path = Path(model_dir).expanduser()
    if not path.is_absolute():
        path = Path(__file__).resolve().parents[1] / path
    with _INDEX_LOCK:
        return _encoder(path.resolve())


def _passages(title: str, text: str) -> list[str]:
    body = article_body(text)
    # Keep the title with each passage and overlap neighbouring sections.
    starts = range(0, max(1, len(body) - 60), _PASSAGE_LENGTH - 60)
    return [f"passage: {title}. {body[start:start + _PASSAGE_LENGTH]}" for start in list(starts)[:4]]


def article_body(text: str) -> str:
    return " ".join(_ARTICLE_HEADING.sub("", text).split())


@lru_cache(maxsize=32)
def _passage_index(encoder: Encoder, text_pairs: tuple[tuple[str, str], ...]):
    chunks = [_passages(title, text) for title, text in text_pairs]
    offsets = tuple(accumulate(map(len, chunks), initial=0))
    return encoder.encode([passage for group in chunks for passage in group]), offsets


def semantic_relevance(encoder: Encoder, query: str, articles: list[dict]) -> list[float]:
    """Compare the question to previously encoded official provisions."""
    query_vector = encoder.encode([f"query: {query}"])[0]
    relevance = []
    for _, provisions in groupby(articles, key=itemgetter("law")):
        text_pairs = tuple((article["title"], article["text"]) for article in provisions)
        with _INDEX_LOCK:
            index, offsets = _passage_index(encoder, text_pairs)
        scores = index @ query_vector
        relevance.extend(float(scores[start:end].max()) for start, end in zip(offsets, offsets[1:]))
    return relevance


@lru_cache(maxsize=16)
def _reference_index(encoder: Encoder, texts: tuple[str, ...]):
    return encoder.encode([f"passage: {text}" for text in texts])


def _reference_scores(encoder, query_vector, records) -> dict:
    if not records:
        return {}
    with _INDEX_LOCK:
        vectors = _reference_index(encoder, tuple(text for text, _ in records))
    scores = vectors @ query_vector
    best = sorted(range(len(scores)), key=lambda i: -scores[i])[:_REFERENCE_LIMIT]
    references = {}
    for index in best:
        _, articles = records[index]
        # A general guide covering several provisions gives each less support.
        score = float(scores[index]) - 0.009 * log2(len(articles))
        for article in articles:
            references[article] = max(references.get(article, 0.0), score)
    return references


def reference_support(encoder: Encoder, query: str, reference_date: str) -> tuple[dict, dict]:
    """Match independent views of the existing corpus without changing lexical rules."""
    query_vector = encoder.encode([f"query: {query}"])[0]
    topics = tuple(
        (f"{topic.everyday}. {topic.legal}",
         tuple((topic.law, statutes.article_label(key)) for key in labor_terms.topic_articles(topic)))
        for topic in labor_terms.TOPICS if labor_terms.topic_articles(topic)
    )
    guides = workplace_retrieval.semantic_guides(reference_date)
    return (_reference_scores(encoder, query_vector, topics),
            _reference_scores(encoder, query_vector, guides))
