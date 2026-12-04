"""단일 Agent 실행 골조 (M1 담당 구현 영역)."""
from __future__ import annotations

import logging
from typing import Any

from .tools import get_registered_tools

logger = logging.getLogger(__name__)


def run_agent(payload: dict[str, Any]) -> dict[str, Any]:
    """
    TODO(M1):
    1. LangGraph StateGraph 구성 (요청분석 -> Agent 판단 -> Tool 실행 -> 검증 -> 응답)
    2. get_registered_tools()로 M2/M3 Tool 바인딩
    3. _job.html P3 구조(summary_items, calculations, precedents)로 변환해 반환
    """
    tools = get_registered_tools()
    law_res = tools["search_law_articles"](
        issue=payload.get("question", ""),
        reference_date=payload.get("reference_date", "2026-12-01"),
        categories=payload.get("categories", []),
    )
    logger.info("Agent 골조 실행 완료: law_status=%s", law_res.get("status"))

    return {
        "status": "completed",
        "summary_items": [
            {
                "topic_id": 1,
                "severity": "warning",
                "title": "초기 골조 응답 (M1 구현 예정)",
                "description": "Agent 그래프 연결 후 실제 분석 요약이 표시됩니다.",
                "law_refs": law_res.get("sources", []),
                "source_highlights": [],
            }
        ],
        "calculations": [],
        "precedents": [],
        "missing_inputs": law_res.get("missing_inputs", []),
        "disclaimer": "본 서비스는 일반적인 법령 정보 제공이며 법률 자문이 아닙니다.",
    }
