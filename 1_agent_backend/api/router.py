"""FastAPI 라우터 골조 — 루트 README.md의 API 계약 기준."""
from __future__ import annotations

from importlib import import_module
import os
from pathlib import Path
from secrets import compare_digest

from dotenv import load_dotenv
from fastapi import APIRouter, File, Header, HTTPException, UploadFile
from starlette.concurrency import run_in_threadpool

from .file_store import ROOT, authorized_file, cleanup_expired, delete_file, save_upload
from .review_store import create_review, remove_file_reviews

contracts = import_module("1_agent_backend.schemas.contracts")
graph = import_module("1_agent_backend.agent.graph")
tools_mod = import_module("1_agent_backend.agent.tools")

router = APIRouter()


def _require_reviewer_key(provided: str | None) -> None:
    load_dotenv(ROOT / ".env", override=False)
    configured = os.getenv("M1_REVIEW_API_KEY")
    if not configured:
        raise HTTPException(status_code=503, detail="검토자 인증 키가 설정되지 않았습니다.")
    if not provided or not compare_digest(provided, configured):
        raise HTTPException(status_code=403, detail="검토자 인증에 실패했습니다.")


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": "0.1.0"}


@router.post("/v1/files", response_model=contracts.FileUploadResponse)
async def upload_file(file: UploadFile = File(...)):
    """파일을 불투명 ID로 보관하고 M3 기본 추출·마스킹을 확인한다."""
    filename = Path(file.filename or "uploaded").name
    try:
        # M1: 새 업로드가 들어올 때 보관 기간이 끝난 M1 관리 파일을 정리한다.
        cleanup_expired()
        file_id, path, access_token = await save_upload(file)
    except (ValueError, OSError):
        return contracts.FileUploadResponse(
            status="error", file_id="", filename=filename,
            kind="unknown", pages=0, masked=False,
        )
    try:
        result = await run_in_threadpool(
            tools_mod.get_registered_tools()["extract_document_facts"], file_id, str(path)
        )
        checked = contracts.ToolResponse.model_validate(result)
    except Exception:
        path.unlink(missing_ok=True)
        (path.parent / f"{file_id}.meta.json").unlink(missing_ok=True)
        return contracts.FileUploadResponse(
            status="error", file_id="", filename=filename,
            kind="unknown", pages=0, masked=False,
        )
    if checked.status == "error" or not checked.data.get("masked"):
        path.unlink(missing_ok=True)
        (path.parent / f"{file_id}.meta.json").unlink(missing_ok=True)
        return contracts.FileUploadResponse(
            status="error", file_id="", filename=filename,
            kind="unknown", pages=0, masked=False,
        )
    return contracts.FileUploadResponse(
        status="success", file_id=file_id, filename=filename,
        kind=checked.data.get("kind", "unknown"), pages=checked.data.get("pages", 0),
        masked=True,
        access_token=access_token,
    )


@router.post("/v1/analyze", response_model=contracts.AnalyzeResponse)
def analyze(req: contracts.AnalyzeRequest):
    """P1~P3 핵심 분석 엔드포인트."""
    # M1: file_id 추측만으로 다른 업로드 문서를 분석할 수 없게 토큰을 확인한다.
    cleanup_expired()
    for file_id in req.file_ids:
        if authorized_file(file_id, req.file_access_tokens.get(file_id)) is None:
            raise HTTPException(status_code=403, detail="업로드 파일 접근 권한이 없거나 보관 기간이 지났습니다.")
    result = graph.run_agent(req.model_dump())
    return contracts.AnalyzeResponse(**result)


@router.delete("/v1/files/{file_id}")
def remove_file(file_id: str, x_m1_file_token: str | None = Header(default=None)):
    """Upload token holder can remove the source and invalidate its reviews."""
    # M1: 원본 삭제 시 메타데이터도 함께 삭제하며 기존 검토 기록은 해시 검증에서 무효화된다.
    cleanup_expired()
    if not delete_file(file_id, x_m1_file_token):
        raise HTTPException(status_code=403, detail="업로드 파일 접근 권한이 없습니다.")
    remove_file_reviews(file_id)
    return {"status": "deleted", "file_id": file_id}


@router.post("/v1/reviews", response_model=contracts.ReviewResponse)
async def approve_review(req: contracts.ReviewRequest,
                         x_m1_review_key: str | None = Header(default=None)):
    """Authorized reviewer records exact input/file hashes before calculation."""
    _require_reviewer_key(x_m1_review_key)
    # M1: 검토자 키와 별개로 각 업로드 파일의 소유 토큰도 검증한다.
    cleanup_expired()
    for file_id in req.file_ids:
        if authorized_file(file_id, req.file_access_tokens.get(file_id)) is None:
            raise HTTPException(status_code=403, detail="업로드 파일 접근 권한이 없거나 보관 기간이 지났습니다.")
    inputs = req.confirmed_inputs
    fields = inputs.get("confirmed_fact_fields", [])
    if not isinstance(fields, list) or any(not isinstance(field, str) for field in fields):
        raise HTTPException(status_code=422, detail="confirmed_fact_fields는 문자열 목록이어야 합니다.")
    if len(req.file_ids) > 5 or len(set(req.file_ids)) != len(req.file_ids):
        raise HTTPException(status_code=422, detail="검토할 파일은 중복 없이 최대 5개여야 합니다.")
    if fields and not req.file_ids:
        raise HTTPException(status_code=422, detail="문서 사실 확인에는 업로드 파일이 필요합니다.")
    if req.file_ids:
        if inputs.get("document_review_confirmed") is not True or inputs.get("privacy_review_confirmed") is not True:
            raise HTTPException(status_code=422, detail="문서 원본과 개인정보 확인이 필요합니다.")
        selected = inputs.get("calculation_file_id") or (req.file_ids[0] if len(req.file_ids) == 1 else None)
        if inputs.get("calculation_file_id") and selected not in req.file_ids:
            raise HTTPException(status_code=422, detail="계산 대상 파일이 업로드 목록에 없습니다.")
        if fields and selected not in req.file_ids:
            raise HTTPException(status_code=422, detail="확인할 문서를 선택해야 합니다.")
        if fields:
            from .file_store import resolve_file
            path = resolve_file(selected)
            if path is None:
                raise HTTPException(status_code=422, detail="검토할 업로드 파일을 찾을 수 없습니다.")
            try:
                checked = await run_in_threadpool(
                    tools_mod.get_registered_tools()["extract_document_facts"], selected, str(path)
                )
                data = contracts.ToolResponse.model_validate(checked)
            except Exception:
                raise HTTPException(status_code=422, detail="문서 사실 검증에 실패했습니다.") from None
            available = {fact.get("field") for fact in data.data.get("facts", [])
                         if isinstance(fact, dict)}
            if data.status != "success" or not data.data.get("masked") or not set(fields) <= available:
                raise HTTPException(status_code=422, detail="확인한 문서 사실을 찾을 수 없습니다.")
    try:
        record = create_review(req.model_dump(exclude={"reviewer_id"}), req.reviewer_id)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None
    return contracts.ReviewResponse(**record)

@router.post("/v1/files/{file_id}/precision")
async def analyze_precision(
    file_id: str,
    x_m1_file_token: str | None = Header(default=None),
):
    cleanup_expired()

    path = authorized_file(file_id, x_m1_file_token)
    if path is None:
        raise HTTPException(
            status_code=403,
            detail="업로드 파일 접근 권한이 없거나 보관 기간이 지났습니다.",
        )

    try:
        result = await run_in_threadpool(
            tools_mod.get_registered_tools()["analyze_document_precisely"],
            file_id,
            str(path),
        )
    except Exception as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from None

    return result


@router.get("/v1/laws/search")
def search_laws(q: str, reference_date: str = "2026-12-01"):
    """P4 법조항 직접 검색 엔드포인트."""
    tools = tools_mod.get_registered_tools()
    return tools["search_law_articles"](issue=q, reference_date=reference_date)


@router.get("/v1/precedents")
def search_precedents(q: str, limit: int = 5):
    """P4 관련 판례·사례 조회 엔드포인트."""
    tools = tools_mod.get_registered_tools()
    return tools["search_precedents"](query=q, limit=limit)
