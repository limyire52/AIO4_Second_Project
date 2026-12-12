"""FastAPI 라우터 골조 — 루트 README.md의 API 계약 기준."""
from __future__ import annotations

from importlib import import_module
import json
import logging
import os
from queue import SimpleQueue
from threading import Thread
from time import perf_counter
from pathlib import Path
from secrets import compare_digest

from dotenv import load_dotenv
from fastapi import APIRouter, File, Header, HTTPException, UploadFile, Response
from fastapi.responses import StreamingResponse
from starlette.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from .file_store import ROOT, authorized_file, cleanup_expired, delete_file, save_upload
from .extraction_cache import save_extraction, load_extraction, delete_extraction
from .document_preview import page_png, evidence_boxes, roster_pdf_cell_boxes
from .review_store import create_review, remove_file_reviews
from .session_store import create_session, load_session, update_session, save_focus, save_clarifications, delete_case_sessions
from ..agent.case_store import SQLiteCaseRepository, record_local_case


def _remember_clarifications(session_id: str, result: dict, asked: list[str] | None = None,
                             turn_count: int = 0) -> None:
    """M1: 화면에 보낸 확인 질문만 기록해 다음 턴의 중복 질문을 막는다."""
    missing = set(result.get("missing_inputs") or [])
    shown = [question for issue in result.get("issue_links", []) if isinstance(issue, dict)
             for question in issue.get("clarifications", [])
             if isinstance(question, str) and question.strip() in missing]
    if not shown:
        shown = result.get("followup_questions") or []
    save_clarifications(session_id, [*(asked or []), *shown], turn_count)
from .roster_analysis import local_roster_response


def _mark_roster_comparison(payload: dict, result: dict) -> None:
    payload["_roster_comparison_ready"] = bool((result.get("payroll") or {}).get("records"))

contracts = import_module("1_agent_backend.schemas.contracts")
graph = import_module("1_agent_backend.agent.graph")
tools_mod = import_module("1_agent_backend.agent.tools")

router = APIRouter()
timing_logger = logging.getLogger("uvicorn.error")


def _require_reviewer_key(provided: str | None) -> None:
    load_dotenv(ROOT / ".env", override=False)
    configured = os.getenv("M1_REVIEW_API_KEY")
    if not configured:
        raise HTTPException(status_code=503, detail="검토자 인증 키가 설정되지 않았습니다.")
    if not provided or not compare_digest(provided, configured):
        raise HTTPException(status_code=403, detail="검토자 인증에 실패했습니다.")


def _check_case_request(req: contracts.AnalyzeRequest) -> None:
    if req.case_id and not req.thread_id:
        raise HTTPException(status_code=422, detail="case_id에는 thread_id가 필요합니다.")
    if req.thread_id:
        case = SQLiteCaseRepository().load(req.thread_id)
        if case is None or (req.case_id and case.case_id != req.case_id):
            raise HTTPException(status_code=404, detail="상담이 없거나 만료되었습니다.")


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": "0.1.0"}


@router.post("/v1/files", response_model=contracts.FileUploadResponse)
async def upload_file(file: UploadFile = File(...)):
    """파일을 불투명 ID로 보관하고 M3 기본 추출·마스킹을 확인한다."""
    started = perf_counter()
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
        extraction_started = perf_counter()
        result = await run_in_threadpool(
            tools_mod.get_registered_tools()["extract_document_facts"], file_id, str(path)
        )
        timing_logger.info("M1 upload extraction duration=%.3fs", perf_counter() - extraction_started)
        checked = contracts.ToolResponse.model_validate(result)
    except Exception:
        path.unlink(missing_ok=True)
        (path.parent / f"{file_id}.meta.json").unlink(missing_ok=True)
        return contracts.FileUploadResponse(
            status="error", file_id="", filename=filename,
            kind="unknown", pages=0, masked=False,
        )
    # 페이지별 실패가 있어도 읽힌 마스킹 자료가 있으면 분석에서 실패 쪽을 표시한다.
    usable = bool(checked.data.get("facts") or any(checked.data.get("masked_pages") or []))
    if not checked.data.get("masked") or (checked.status == "error" and not usable):
        path.unlink(missing_ok=True)
        (path.parent / f"{file_id}.meta.json").unlink(missing_ok=True)
        return contracts.FileUploadResponse(
            status="error", file_id="", filename=filename,
            kind="unknown", pages=0, masked=False, error=checked.error or '문서 형식·손상·판독 환경을 확인하세요.',
        )
    # M1: upload extraction is reused by /v1/analyze after file hash verification.
    try:
        save_extraction(file_id, path, checked.model_dump())
    except OSError:
        pass  # A cache write failure must not turn a valid upload into an error.
    timing_logger.info("M1 upload total duration=%.3fs", perf_counter() - started)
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
    _check_case_request(req)
    for file_id in req.file_ids:
        if authorized_file(file_id, req.file_access_tokens.get(file_id)) is None:
            raise HTTPException(status_code=403, detail="업로드 파일 접근 권한이 없거나 보관 기간이 지났습니다.")
    payload = req.model_dump()
    local = local_roster_response(payload)
    if local is not None:
        _mark_roster_comparison(payload, local)
        roster_state = local.pop('_roster_state', None)
        if roster_state is not None:
            payload['_roster_state'] = roster_state
        # 계산을 마친 뒤에도 같은 근무표·대상자를 놓고 후속 질문할 수 있게 한다.
        record_local_case(payload, local)
        session_payload = {**payload, "case_id": local["case_id"], "thread_id": local["thread_id"]}
        local['session_id'] = create_session(session_payload, local.get('missing_inputs', []))
        save_focus(local['session_id'], {"skill": "overtime", "topic": "근무시간·임금"}, [])
        if payload.get('_roster_state') is not None:
            session_payload['_roster_state'] = payload['_roster_state']
            update_session(local['session_id'], session_payload, local.get('missing_inputs', []))
        return contracts.AnalyzeResponse.model_validate(local)
    started = perf_counter()
    result = graph.run_agent(req.model_dump())
    # 완료된 일반 분석도 같은 문서를 놓고 후속 질문을 이어갈 수 있게 한다.
    session_payload = {**payload, "case_id": result.get("case_id"), "thread_id": result.get("thread_id")}
    if result.get("contract_review"):
        session_payload["_contract_comparison_pending"] = True
    result["session_id"] = create_session(session_payload, result.get("missing_inputs", []))
    _remember_clarifications(result["session_id"], result)
    save_focus(result["session_id"], result.get("question_focus", {}), result.get("matched_issues", []))
    timing_logger.info("M1 analysis run_id=%s total duration=%.3fs",
                       result.get("run_id"), perf_counter() - started)
    return contracts.AnalyzeResponse(**result)


@router.post("/v1/analyze/{session_id}/continue", response_model=contracts.AnalyzeResponse)
def continue_analyze(session_id: str, req: contracts.ContinueAnalyzeRequest):
    """추가 답변을 기존 분석 요청에 누적하고 같은 흐름을 이어간다."""
    cleanup_expired()
    session = load_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="분석 세션이 없거나 만료되었습니다.")

    payload = dict(session["request"])
    file_ids = payload.get("file_ids") or []
    tokens = payload.get("file_access_tokens") or {}
    for file_id in file_ids:
        if authorized_file(file_id, tokens.get(file_id)) is None:
            raise HTTPException(status_code=403, detail="분석 파일 접근 권한이 없거나 만료되었습니다.")

    if (payload.get("_contract_comparison_pending") and req.mode == "answer"
            and req.answer.strip().lower() in {"네", "예", "응", "좋아요", "그래요", "yes"}):
        payload.pop("_contract_comparison_pending", None)
        update_session(session_id, payload, [])
        return contracts.AnalyzeResponse(
            status="needs_input", session_id=session_id,
            case_id=payload.get("case_id"), thread_id=payload.get("thread_id"),
            followup={"kind": "contract_comparison_upload"},
            answer="대조할 임금 지급 내역(급여명세서 등)이나 서명된 계약서 원본을 첨부해 주세요. 임금 내역을 올릴 때는 계약서도 함께 첨부해 주시면 두 문서의 임금 항목을 비교할 수 있습니다. 서명은 원본의 서명란을 확인하겠습니다.",
        )
    payload.pop("_contract_comparison_pending", None)

    if payload.get('_roster_state') is not None:
        local = local_roster_response(payload, answer=req.answer, mode=req.mode)
        if local is None:
            raise HTTPException(status_code=422, detail='근무표 파일을 확인하고 다시 업로드해 주세요.')
        _mark_roster_comparison(payload, local)
        roster_state = local.pop('_roster_state', None)
        if roster_state is not None:
            payload['_roster_state'] = roster_state
        if req.mode == "question" and payload.get("payroll"):
            payload["payroll"] = None
        record_local_case(payload, local)
        local['session_id'] = session_id
        payload.update(case_id=local["case_id"], thread_id=local["thread_id"])
        update_session(session_id, payload, local.get('missing_inputs', []))
        save_focus(session_id, {"skill": "overtime", "topic": "근무시간·임금"}, [])
        return contracts.AnalyzeResponse.model_validate(local)
    previous = payload.get("additional_note") or ""
    if req.mode == "question":
        # 새 질문에서는 이전 결론 대신 주제·기간만 이어받아 다시 조회한다.
        prior = dict(session.get("focus") or {})
        selected = (session.get("issue_titles") or {}).get(str(req.selected_issue_id))
        if selected:
            from ..agent.question_skills import choose_skill
            prior = choose_skill(selected, prior)
        payload["_prior_focus"] = prior
        payload["question"] = req.answer
        asked, turn_count = [], 0
    else:
        payload["additional_note"] = f"{previous}\n추가 답변: {req.answer}".strip()
        asked = list(session.get("asked_clarifications") or [])
        turn_count = int(session.get("clarify_turn_count") or 0) + 1
        payload["_asked_clarifications"] = asked
        payload["_clarify_turn_count"] = turn_count
        payload["_latest_answer"] = req.answer
    local = local_roster_response(payload, answer=req.answer, mode=req.mode)
    if local is not None:
        _mark_roster_comparison(payload, local)
        roster_state = local.pop('_roster_state', None)
        if roster_state is not None:
            payload['_roster_state'] = roster_state
        if req.mode == "question" and payload.get("payroll"):
            payload["payroll"] = None
        record_local_case(payload, local)
        local['session_id'] = session_id
        payload.update(case_id=local["case_id"], thread_id=local["thread_id"])
        update_session(session_id, payload, local.get('missing_inputs', []))
        save_focus(session_id, {"skill": "overtime", "topic": "근무시간·임금"}, [])
        return contracts.AnalyzeResponse.model_validate(local)
    result = graph.run_agent(payload)
    result["session_id"] = session_id
    payload.update(case_id=result.get("case_id"), thread_id=result.get("thread_id"))
    payload.pop("_prior_focus", None)
    payload.pop("_asked_clarifications", None)
    payload.pop("_clarify_turn_count", None)
    payload.pop("_latest_answer", None)
    if result.get("contract_review"):
        payload["_contract_comparison_pending"] = True
    update_session(session_id, payload, result.get("missing_inputs", []))
    _remember_clarifications(session_id, result, asked, turn_count)
    save_focus(session_id, result.get("question_focus", {}), result.get("matched_issues", []))
    return contracts.AnalyzeResponse(**result)


class RosterDocumentComparisonRequest(BaseModel):
    file_id: str
    file_access_token: str


@router.post("/v1/analyze/{session_id}/compare-document", response_model=contracts.AnalyzeResponse)
def compare_roster_document(session_id: str, req: RosterDocumentComparisonRequest):
    """Compare a newly uploaded document against the saved roster calculation."""
    cleanup_expired()
    session = load_session(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="분석 세션이 없거나 만료되었습니다.")
    path = authorized_file(req.file_id, req.file_access_token)
    if path is None:
        raise HTTPException(status_code=403, detail="문서 접근 권한이 없거나 만료되었습니다.")
    payload = session["request"]
    if not payload.get("_roster_state") or not payload.get("_roster_comparison_ready") or not payload.get("thread_id"):
        raise HTTPException(status_code=422, detail="먼저 근무표 계산을 완료해 주세요.")
    case = SQLiteCaseRepository().load(payload["thread_id"])
    if case is None or case.case_id != payload.get("case_id") or not case.calc_result:
        raise HTTPException(status_code=422, detail="근무표 계산 결과를 찾지 못했습니다.")
    document = load_extraction(req.file_id, path)
    if document is None:
        raise HTTPException(status_code=422, detail="업로드 문서의 판독 결과를 찾지 못했습니다. 다시 올려 주세요.")
    from ..agent.roster_document_comparison import compare
    try:
        result = compare(case.calc_result, document)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    result.update(session_id=session_id, case_id=case.case_id, thread_id=case.thread_id)
    return contracts.AnalyzeResponse.model_validate(result)


@router.post("/v1/analyze/stream")
def analyze_stream(req: contracts.AnalyzeRequest):
    """Stream real LangGraph node events and the final validated response as NDJSON."""
    # Events contain fixed labels only; uploaded text and internal reasoning stay off the stream.
    cleanup_expired()
    _check_case_request(req)
    for file_id in req.file_ids:
        if authorized_file(file_id, req.file_access_tokens.get(file_id)) is None:
            raise HTTPException(status_code=403, detail="업로드 파일 접근 권한이 없거나 보관 기간이 지났습니다.")

    payload = req.model_dump()
    local = local_roster_response(payload)
    if local is not None:
        _mark_roster_comparison(payload, local)
        if local.get('_roster_state') is not None:
            payload['_roster_state'] = local.pop('_roster_state')
        record_local_case(payload, local)
        session_payload = {**payload, "case_id": local["case_id"], "thread_id": local["thread_id"]}
        local['session_id'] = create_session(session_payload, local.get('missing_inputs', []))
        if payload.get('_roster_state') is not None:
            session_payload['_roster_state'] = payload['_roster_state']
            update_session(local['session_id'], session_payload, local.get('missing_inputs', []))
        save_focus(local['session_id'], {"skill": "overtime", "topic": "근무시간·임금"}, [])
        def local_events():
            yield json.dumps({'type': 'progress', 'stage': 'roster', 'status': 'completed',
                              'message': '근무표 기록을 확인했습니다.'}, ensure_ascii=False)+'\n'
            yield json.dumps({'type': 'result', 'data': contracts.AnalyzeResponse.model_validate(local).model_dump(mode='json')}, ensure_ascii=False)+'\n'
        return StreamingResponse(local_events(), media_type='application/x-ndjson', headers={'Cache-Control': 'no-store'})

    def events():
        output = SimpleQueue()

        def publish(event: dict):
            output.put({"type": "progress", **event})

        def worker():
            started = perf_counter()
            try:
                result = graph.run_agent(req.model_dump(), progress_callback=publish)
                # 스트리밍 경로도 REST와 동일하게 완료 후 이어가기 세션을 생성한다.
                session_payload = {**payload, "case_id": result.get("case_id"), "thread_id": result.get("thread_id")}
                if result.get("contract_review"):
                    session_payload["_contract_comparison_pending"] = True
                result["session_id"] = create_session(session_payload, result.get("missing_inputs", []))
                _remember_clarifications(result["session_id"], result)
                save_focus(result["session_id"], result.get("question_focus", {}), result.get("matched_issues", []))
                validated = contracts.AnalyzeResponse.model_validate(result)
                output.put({"type": "result", "data": validated.model_dump(mode="json")})
            except Exception as exc:
                timing_logger.error("M1 stream failed: type=%s", type(exc).__name__)
                output.put({"type": "error", "message": "분석을 완료하지 못했습니다. 서버 로그를 확인해 주세요."})
            finally:
                timing_logger.info("M1 streamed analysis run_id=%s total duration=%.3fs",
                                   result.get("run_id"), perf_counter() - started)
                output.put(None)

        Thread(target=worker, daemon=True).start()
        while (event := output.get()) is not None:
            yield json.dumps(event, ensure_ascii=False) + "\n"

    return StreamingResponse(events(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.delete("/v1/cases/{case_id}")
def remove_case(case_id: str):
    """Remove a consultation checkpoint and its case index."""
    if not SQLiteCaseRepository().delete(case_id):
        raise HTTPException(status_code=404, detail="상담이 없거나 만료되었습니다.")
    delete_case_sessions(case_id)
    return {"status": "deleted", "case_id": case_id}


@router.delete("/v1/files/{file_id}")
def remove_file(file_id: str, x_m1_file_token: str | None = Header(default=None)):
    """Upload token holder can remove the source and invalidate its reviews."""
    # M1: 원본 삭제 시 메타데이터도 함께 삭제하며 기존 검토 기록은 해시 검증에서 무효화된다.
    cleanup_expired()
    if not delete_file(file_id, x_m1_file_token):
        raise HTTPException(status_code=403, detail="업로드 파일 접근 권한이 없습니다.")
    delete_extraction(file_id)
    remove_file_reviews(file_id)
    return {"status": "deleted", "file_id": file_id}


@router.get("/v1/files/{file_id}/pages/{page}")
async def preview_page(file_id: str, page: int, x_m1_file_token: str | None = Header(default=None)):
    path = authorized_file(file_id, x_m1_file_token)
    if path is None:
        raise HTTPException(status_code=403, detail="문서 접근 권한이 없습니다.")
    try:
        content = await run_in_threadpool(page_png, path, page)
    except (ValueError, OSError):
        raise HTTPException(status_code=422, detail="해당 쪽의 원문 이미지를 만들 수 없습니다.") from None
    return Response(content=content, media_type="image/png", headers={"Cache-Control": "no-store"})


class PreviewLocationRequest(BaseModel):
    text: str = Field(max_length=300)
    terms: list[str] = Field(default_factory=list, max_length=5)
    source_part: str | None = Field(default=None, max_length=80)
    source_cell: str | None = Field(default=None, max_length=12)


@router.post("/v1/files/{file_id}/locations/{page}")
async def preview_location(file_id: str, page: int, request: PreviewLocationRequest,
                           x_m1_file_token: str | None = Header(default=None)):
    path = authorized_file(file_id, x_m1_file_token)
    if path is None:
        raise HTTPException(status_code=403, detail="문서 접근 권한이 없습니다.")
    try:
        boxes = (await run_in_threadpool(roster_pdf_cell_boxes, path, page, request.text,
                                       request.source_part, request.source_cell)
                 if request.source_part and request.source_cell else [])
        if not boxes:
            boxes = (await run_in_threadpool(evidence_boxes, path, page, request.text, request.terms)
                     if request.terms else await run_in_threadpool(evidence_boxes, path, page, request.text))
    except (ValueError, OSError):
        raise HTTPException(status_code=422, detail="해당 쪽의 근거 위치를 읽을 수 없습니다.") from None
    return Response(content=PreviewLocationResponse(boxes=boxes, matched=bool(boxes)).model_dump_json(),
                    media_type="application/json", headers={"Cache-Control": "no-store"})


class PreviewLocationResponse(BaseModel):
    boxes: list[dict[str, float]]
    matched: bool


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
