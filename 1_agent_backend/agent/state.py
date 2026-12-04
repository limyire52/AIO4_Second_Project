"""LangGraph 단일 Agent 상태(State) 골조."""
from __future__ import annotations

from typing import Any, TypedDict


class AgentState(TypedDict, total=False):
    question: str
    categories: list[str]
    additional_note: str | None
    reference_date: str
    file_ids: list[str]
    issues: list[str]
    facts: list[dict[str, Any]]
    sources: list[dict[str, Any]]
    calculations: list[dict[str, Any]]
    precedents: list[dict[str, Any]]
    missing_inputs: list[str]
    tool_results: list[dict[str, Any]]
    step_count: int
    status: str
    summary_items: list[dict[str, Any]]
