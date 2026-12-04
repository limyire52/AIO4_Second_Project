"""M2 법령 검색 Tool 골조 (담당: 김지훈)."""
from __future__ import annotations

from typing import Any


def search_law_articles(
    issue: str,
    reference_date: str,
    categories: list[str] | None = None,
    limit: int = 8,
) -> dict[str, Any]:
    """
    TODO(M2):
    - 국가법령정보센터(law.go.kr) Open API로 issue/categories 기반 조문 검색
    - reference_date 기준 시행 중인 법령 우선 반환
    - 결과 없으면 status="empty", API 오류 시 status="error" 반환 (지어내기 금지)
    """
    _ = (issue, reference_date, categories, limit)
    sample_source = {
        "law": "근로기준법",
        "article": "제56조 제1항",
        "summary": "연장근로 시 통상임금의 50% 이상 가산 지급",
        "effective_date": "2026-01-01",
        "url": "https://www.law.go.kr/법령/근로기준법/제56조",
        "verified": "unknown",
    }
    return {
        "status": "success",
        "data": {"articles": [sample_source]},
        "sources": [sample_source],
        "missing_inputs": [],
        "error": None,
    }
