"""공통 입출력 계약 모델 (Pydantic v2) — M1~M4 단일 기준."""
from __future__ import annotations

from typing import Any, Literal
from pydantic import BaseModel, Field

ToolStatus = Literal["success", "empty", "missing_input", "error"]
AnalyzeStatus = Literal["completed", "partial", "needs_input", "out_of_scope", "failed"]
SeverityLevel = Literal["danger", "warning", "ok"]
CalcType = Literal["overtime", "minwage", "annual", "injury"]


class LawRef(BaseModel):
    law: str
    article: str
    summary: str
    url: str
    effective_date: str | None = None
    verified: Literal["verified", "changed", "missing", "unknown"] = "unknown"


class ToolResponse(BaseModel):
    """M2, M3 모든 Tool 함수가 반드시 지켜야 하는 공통 응답 형식."""
    status: ToolStatus
    data: dict[str, Any] = Field(default_factory=dict)
    sources: list[dict[str, Any]] = Field(default_factory=list)
    missing_inputs: list[str] = Field(default_factory=list)
    error: str | None = None


class FileUploadResponse(BaseModel):
    status: Literal["success", "error"]
    file_id: str
    filename: str
    kind: Literal["contract", "payslip", "unknown"] = "unknown"
    pages: int = 1
    masked: bool = True


class AnalyzeRequest(BaseModel):
    question: str = Field(..., max_length=2000)
    categories: list[str] = Field(default_factory=list)
    additional_note: str | None = None
    file_ids: list[str] = Field(default_factory=list)
    reference_date: str = Field(..., description="YYYY-MM-DD 기준일")


class SourceHighlight(BaseModel):
    source_type: Literal["pdf_row", "user_text"]
    label: str | None = None
    raw_text: str
    page: int | None = None
    badge: str


class SummaryItem(BaseModel):
    topic_id: int
    severity: SeverityLevel
    title: str
    description: str
    law_refs: list[LawRef] = Field(default_factory=list)
    source_highlights: list[SourceHighlight] = Field(default_factory=list)


class CalculationDetail(BaseModel):
    calc_type: CalcType
    badge: str
    law: str
    expected_amount: int | None = None
    actual_amount: int | None = None
    rows: list[list[str]] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)


class PrecedentItem(BaseModel):
    case_no: str
    summary: str
    url: str


class AnalyzeResponse(BaseModel):
    """_job.html P3(3단 패널·계산 모달) 및 P4와 연동되는 최종 응답."""
    status: AnalyzeStatus
    summary_items: list[SummaryItem] = Field(default_factory=list)
    calculations: list[CalculationDetail] = Field(default_factory=list)
    precedents: list[PrecedentItem] = Field(default_factory=list)
    missing_inputs: list[str] = Field(default_factory=list)
    disclaimer: str = "본 서비스는 일반적인 법령 정보 제공이며 법률 자문이 아닙니다."
