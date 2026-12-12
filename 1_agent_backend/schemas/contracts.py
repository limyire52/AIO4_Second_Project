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
    access_token: str | None = None
    error: str | None = None


class AnalyzeRequest(BaseModel):
    question: str = Field(..., max_length=2000)
    categories: list[str] = Field(default_factory=list)
    additional_note: str | None = None
    file_ids: list[str] = Field(default_factory=list)
    file_access_tokens: dict[str, str] = Field(default_factory=dict)
    confirmed_inputs: dict[str, Any] = Field(default_factory=dict)
    reference_date: str | None = Field(default=None, description="YYYY-MM-DD 기준일")
    review_id: str | None = None
    payroll: dict[str, Any] | None = Field(default=None, description='서버 내부 전용 근무표 계산 설정. 외부 LLM에 전달하지 않음')
    case_id: str | None = None
    thread_id: str | None = None


class ReviewRequest(BaseModel):
    reviewer_id: str = Field(min_length=1, max_length=100)
    question: str = Field(min_length=1, max_length=2000)
    reference_date: str
    categories: list[str] = Field(default_factory=list)
    additional_note: str | None = None
    file_ids: list[str] = Field(default_factory=list)
    file_access_tokens: dict[str, str] = Field(default_factory=dict)
    confirmed_inputs: dict[str, Any] = Field(default_factory=dict)


class ReviewResponse(BaseModel):
    review_id: str
    reviewer_id: str
    created_at: str
    expires_at: str


class SourceHighlight(BaseModel):
    source_type: Literal["pdf_row", "document_row", "user_text"]
    label: str | None = None
    raw_text: str
    page: int | None = None
    badge: str
    file_id: str | None = None
    location_basis: str | None = None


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
    mode: str | None = None
    formula: str | None = None
    document_evidence: list[dict[str, Any]] = Field(default_factory=list)
    law_refs: list[LawRef] = Field(default_factory=list)


class PrecedentItem(BaseModel):
    case_no: str
    summary: str
    url: str


class ResponseChoice(BaseModel):
    label: str
    value: str
    action: str = "select"


class ContractReviewIssue(BaseModel):
    level: Literal["위반 소지", "보완 필요", "확인 필요"]
    item: str
    reason: str
    evidence_refs: list[str] = Field(default_factory=list)


class ContractReviewResult(BaseModel):
    verdict: str
    issues: list[ContractReviewIssue] = Field(default_factory=list)
    ok_items: list[str] = Field(default_factory=list)
    follow_up: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)


class PayslipReviewV2(BaseModel):
    headline: str
    rows: list[dict[str, Any]] = Field(default_factory=list)
    items: dict[str, Any] = Field(default_factory=dict)
    warning: str | None = None
    follow_up: str | None = None
    details: dict[str, Any] = Field(default_factory=dict)
    final_note: str


class AnalyzeResponse(BaseModel):
    """_job.html P3(3단 패널·계산 모달) 및 P4와 연동되는 최종 응답."""
    status: AnalyzeStatus
    answer: str = ""
    contract_review: ContractReviewResult | None = Field(default=None, exclude_if=lambda value: value is None)
    payslip_review_v2: PayslipReviewV2 | None = Field(default=None, exclude_if=lambda value: value is None)
    headline: str = ""
    summary: list[str] = Field(default_factory=list)
    cautions: list[str] = Field(default_factory=list)
    assumptions: list[str] = Field(default_factory=list)
    followup: dict[str, Any] | None = None
    evidence_ids: list[str] = Field(default_factory=list)
    law_ids: list[str] = Field(default_factory=list)
    law_lookup_status: Literal["verified", "unavailable"] | None = None
    question_focus: dict[str, Any] = Field(default_factory=dict)
    followup_questions: list[str] = Field(default_factory=list)
    assumed_conditions: list[str] = Field(default_factory=list)
    payroll: dict[str, Any] | None = None
    reference_guidance: list[dict[str, Any]] = Field(default_factory=list)
    session_id: str | None = None
    case_id: str | None = None
    thread_id: str | None = None
    summary_items: list[SummaryItem] = Field(default_factory=list)
    issue_links: list[dict[str, Any]] = Field(default_factory=list)
    matched_issues: list[dict[str, Any]] = Field(default_factory=list)
    matched_concepts: list[str] = Field(default_factory=list)
    highlight_text: str = ""
    narrative_facts: list[dict[str, Any]] = Field(default_factory=list)
    fact_conflicts: list[dict[str, Any]] = Field(default_factory=list)
    overall_assessment: Literal["issue_suspected", "no_issue_found", "needs_review"] = "needs_review"
    calculations: list[CalculationDetail] = Field(default_factory=list)
    choices: list[ResponseChoice] = Field(default_factory=list)
    payroll_summary: list[dict[str, Any]] = Field(default_factory=list)
    roster_evidence: dict[str, Any] | None = None
    documents: list[dict[str, Any]] = Field(default_factory=list)
    precedents: list[PrecedentItem] = Field(default_factory=list)
    missing_inputs: list[str] = Field(default_factory=list)
    disclaimer: str = "본 서비스는 일반적인 법령 정보 제공이며 법률 자문이 아닙니다."


class ContinueAnalyzeRequest(BaseModel):
    answer: str = Field(min_length=1, max_length=2000)
    mode: Literal["answer", "question"] = "answer"
    selected_issue_id: int | None = None

class PrecisionRequest(BaseModel):
    file_access_token: str
    pages: list[int] | None = None
    timeout_seconds: int = Field(default=600, ge=1, le=1800)
