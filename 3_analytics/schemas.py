"""M3 공통 데이터 계약. 다른 모듈은 이 모델의 JSON을 주고받는다."""

from typing import Generic, Literal, TypeVar

from pydantic import BaseModel, ConfigDict, Field

Kind = Literal["contract", "payslip", "work_record", "unknown"]
Status = Literal["success", "empty", "missing_input", "error"]
T = TypeVar("T")


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


class LawSource(Model):
    law: str
    article: str
    title: str | None = None
    effective_date: str | None = None
    url: str | None = None
    verified: Literal["verified", "changed", "missing", "unknown"] = "unknown"


class ToolResult(Model, Generic[T]):
    status: Status
    data: T | None = None
    sources: list[LawSource] = Field(default_factory=list)
    missing_inputs: list[str] = Field(default_factory=list)
    error: str | None = None


class Fact(Model):
    fact_id: str
    field: str
    value: str
    unit: str | None
    source: Literal["document", "user_statement"]
    source_id: str
    kind: Kind
    page: int | None
    raw_text: str
    start: int = Field(ge=0)
    end: int = Field(gt=0)
    extraction_method: Literal["text", "ocr", "user_input"]
    needs_review: bool


class AnalysisData(Model):
    schema_version: Literal["1.0"] = "1.0"
    source_id: str
    kind: Kind
    facts: list[Fact]
    review_topics: list[str]
    unextracted_fields: list[str]
    warnings: list[str] = Field(default_factory=list)


class AnalysisResult(ToolResult[AnalysisData]):
    pass


class LegalReviewRequest(Model):
    """M3에서 M1로 전달하는 사실 묶음. M1이 법령 모듈을 호출한다."""

    schema_version: Literal["1.0"] = "1.0"
    reference_date: str
    analyses: list[AnalysisData]
    review_topics: list[str]


def build_legal_review_request(
    results: list[AnalysisResult], reference_date: str,
) -> LegalReviewRequest:
    from datetime import date

    date.fromisoformat(reference_date)
    if not results or any(r.status != "success" or r.data is None for r in results):
        raise ValueError("성공한 분석 결과를 전달해 주세요. 누락·미확인 항목도 함께 검토해야 합니다.")
    unique = {}
    for result in results:
        data = result.data
        key = (data.source_id, data.kind)
        if key in unique and unique[key] != data:
            raise ValueError("같은 출처의 분석 결과가 서로 다릅니다. 최신 결과를 확인해 주세요.")
        unique[key] = data
    analyses = list(unique.values())
    return LegalReviewRequest(
        reference_date=reference_date, analyses=analyses,
        review_topics=sorted({t for a in analyses for t in a.review_topics}),
    )
