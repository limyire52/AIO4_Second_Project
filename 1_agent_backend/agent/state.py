"""LangGraph 단일 Agent 상태(State) 골조."""
from __future__ import annotations

from typing import Any, TypedDict
from typing import Literal
from pydantic import BaseModel, Field


class Fact(BaseModel):
    value: str | int | float | None = None
    source: Literal["user", "document", "user_correction"]
    evidence_ref: str | None = None
    turn: int = Field(ge=1)
    status: Literal["confirmed", "uncertain"] = "uncertain"


class PendingQuestion(BaseModel):
    slot: str
    text: str
    asked_turn: int = Field(ge=1)


class CaseState(BaseModel):
    case_id: str
    thread_id: str
    schema_version: int = 1
    user_role: Literal["worker", "employer", "unknown"] = "unknown"
    stage: Literal["INTAKE", "ISSUE_IDENTIFICATION", "FACT_FINDING", "LEGAL_RESEARCH", "ANALYSIS", "GUIDANCE", "FOLLOW_UP"] = "INTAKE"
    reference_date: str | None = None
    reference_date_source: Literal["user", "document", "unknown"] = "unknown"
    active_issues: list[str] = Field(default_factory=list)
    resolved_issues: list[str] = Field(default_factory=list)
    facts: dict[str, Fact] = Field(default_factory=dict)
    asked_slots: dict[str, int] = Field(default_factory=dict)
    pending_question: PendingQuestion | None = None
    conflicts: list[str] = Field(default_factory=list)
    document_ids: list[str] = Field(default_factory=list)
    document_slot_status: dict[str, Literal["found", "absent", "failed"]] = Field(default_factory=dict)
    legal_evidence_ids: list[str] = Field(default_factory=list)
    summary: str = Field(default="", max_length=600)
    last_response_format: dict[str, Any] = Field(default_factory=dict)
    person_filter: str | None = None
    document_type: str | None = None
    work_conditions: dict[str, Any] = Field(default_factory=dict)
    issues: list[str] = Field(default_factory=list)
    calc_result: dict[str, Any] = Field(default_factory=dict)
    assumptions: list[str] = Field(default_factory=list)
    answered_questions: list[str] = Field(default_factory=list)
    turn: int = 0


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
