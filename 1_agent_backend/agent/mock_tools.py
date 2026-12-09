"""M1 흐름 개발용 Mock. 법령·판례·계산값을 생성하지 않는다."""
from __future__ import annotations

from typing import Any, Callable


def _response(status: str, missing: list[str] | None = None) -> dict[str, Any]:
    return {"status": status, "data": {}, "sources": [],
            "missing_inputs": missing or [], "error": None}


def search_law_articles(issue: str, reference_date: str,
                        categories: list[str] | None = None, limit: int = 8,
                        *, include_cases: bool = False) -> dict[str, Any]:
    _ = (issue, reference_date, categories, limit, include_cases)
    return _response("empty")


def fetch_law_article(law_name: str, article_no: str) -> dict[str, Any]:
    _ = (law_name, article_no)
    return _response("empty")


def search_precedents(query: str, limit: int = 5) -> dict[str, Any]:
    _ = (query, limit)
    return _response("empty")


def extract_document_facts(file_id: str) -> dict[str, Any]:
    _ = file_id
    return _response("missing_input", ["문서 추출 및 마스킹 연동"])


def calculate_labor(calc_type: str, inputs: dict[str, Any]) -> dict[str, Any]:
    _ = (calc_type, inputs)
    return _response("missing_input", ["계산 Tool 연동"])


def get_mock_tools() -> dict[str, Callable[..., dict[str, Any]]]:
    return {
        "search_law_articles": search_law_articles,
        "fetch_law_article": fetch_law_article,
        "search_precedents": search_precedents,
        "extract_document_facts": extract_document_facts,
        "calculate_labor": calculate_labor,
    }
