"""M2 조문 전문 및 판례 조회 Tool 골조 (담당: 김지훈)."""
from __future__ import annotations

from typing import Any


def fetch_law_article(law_name: str, article_no: str) -> dict[str, Any]:
    """TODO(M2): 법령명과 조문번호로 law.go.kr 현행 조문 전문·시행일·URL 조회."""
    return {
        "status": "success",
        "data": {
            "law": law_name,
            "article": article_no,
            "title": "연장·야간 및 휴일 근로",
            "text": "사용자는 연장근로에 대하여 통상임금의 100분의 50 이상을 가산하여 지급하여야 한다.",
            "effective_date": "2026-01-01",
            "url": f"https://www.law.go.kr/법령/{law_name}/{article_no}",
        },
        "sources": [],
        "missing_inputs": [],
        "error": None,
    }


def search_precedents(query: str, limit: int = 5) -> dict[str, Any]:
    """TODO(M2): P4 화면용 관련 대법원 판례·사례 조회."""
    _ = (query, limit)
    return {
        "status": "success",
        "data": {
            "precedents": [
                {
                    "case_no": "대법원 2020다247190 전원합의체 (2024.12.19)",
                    "summary": "통상임금 고정성 요건 폐기 · 정기상여금의 수당 산입 기준",
                    "url": "https://www.law.go.kr/LSW/precInfoP.do?mode=0&precSeq=609505",
                }
            ]
        },
        "sources": [],
        "missing_inputs": [],
        "error": None,
    }
