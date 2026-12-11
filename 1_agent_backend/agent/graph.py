"""M2의 쟁점별 근거를 분석 API 응답으로 변환한다."""
from __future__ import annotations

import logging
from time import perf_counter
from importlib import import_module
from typing import Any

from pydantic import ValidationError

from .tools import get_registered_tools
from ..api.file_store import resolve_file
from ..api.extraction_cache import load_extraction, save_extraction
from ..api.review_store import valid_review

contracts = import_module("1_agent_backend.schemas.contracts")
logger = logging.getLogger(__name__)
timing_logger = logging.getLogger("uvicorn.error")
DISCLAIMER = "본 서비스는 일반적인 법령 정보 제공이며 법률 자문이 아닙니다."
CALC_TYPES = {"overtime", "minwage", "annual", "injury"}


def _valid_result(value: Any) -> Any:
    if not isinstance(value, dict) or set(contracts.ToolResponse.model_fields) - set(value):
        raise ValueError("Tool 응답의 공통 키가 누락되었습니다.")
    return contracts.ToolResponse.model_validate(value)


def _verified(ref: Any) -> bool:
    return isinstance(ref, dict) and ref.get("verified") == "verified" and all(
        isinstance(ref.get(key), str) and ref[key] for key in ("law", "article", "summary", "url")
    )


def _summary(issue: dict[str, Any]) -> dict[str, Any]:
    refs = [ref for ref in issue.get("law_refs", []) if _verified(ref)]
    highlights = [
        {"source_type": "user_text", "raw_text": mark["text"], "badge": issue["label"]}
        for mark in issue.get("highlights", []) if isinstance(mark, dict) and mark.get("text")
    ]
    questions = issue.get("clarifications", [])
    return {
        "topic_id": issue["issue_id"], "severity": "warning", "title": issue["label"],
        "description": "확인할 사항: " + " ".join(questions) if questions else "관련 근거와 사실관계를 확인하세요.",
        "law_refs": refs, "source_highlights": highlights,
    }


def _calculate_planned(payload: dict[str, Any], law: Any, tools: dict[str, Any],
                       documents: dict[str, Any], confirmed: dict[str, Any],
                       response: dict[str, Any]) -> None:
    """M2가 제안한 유형만 M3에 전달하고 M3의 출처·입력 검증을 보존한다."""
    if law.status != "success":
        return
    plan = law.data.get("analytics_plan") or {}
    planned = plan.get("calculations", [])
    if not isinstance(planned, list):
        response["missing_inputs"].append("계산 계획 확인")
        return
    for item in planned:
        plan_kind = item.get("calc_type") if isinstance(item, dict) else None
        if plan_kind == "injury":
            response["missing_inputs"].append("산재보험 휴업급여 계산은 현재 지원하지 않습니다")
            continue
        kind = {"employer_injury_compensation": "injury",
                "weekly_holiday": "overtime"}.get(plan_kind, plan_kind)
        if kind not in CALC_TYPES:
            continue
        inputs = {key: value for key, value in confirmed.items() if key not in {
            "law_result", "document_result", "reference_date", "confirmed_fact_fields",
            "calculation_file_id", "document_review_confirmed", "privacy_review_confirmed",
        }}
        inputs.update(reference_date=payload.get("reference_date"), law_result=law.model_dump())
        if plan_kind == "employer_injury_compensation":
            inputs["mode"] = "employer_compensation"
        elif plan_kind == "weekly_holiday":
            inputs["mode"] = "weekly_holiday"
        selected_id = confirmed.get("calculation_file_id")
        if selected_id is None and len(documents) == 1:
            selected_id = next(iter(documents))
        if selected_id is not None:
            document = documents.get(selected_id)
            if document is None:
                response["missing_inputs"].append("계산에 사용할 업로드 파일 확인")
                continue
            elif confirmed.get("document_review_confirmed") is True and confirmed.get("privacy_review_confirmed") is True:
                inputs["document_result"] = document.model_dump()
                inputs["confirmed_fact_fields"] = confirmed.get("confirmed_fact_fields", [])
            else:
                response["missing_inputs"].append("문서 수치 원본·개인정보 확인")
        elif len(documents) > 1:
            response["missing_inputs"].append("계산에 사용할 문서 선택")
            continue
        try:
            result = _valid_result(tools["calculate_labor"](calc_type=kind, inputs=inputs))
        except Exception as exc:
            logger.error("계산 Tool 처리 실패: type=%s", type(exc).__name__)
            response["missing_inputs"].append(f"{kind} 계산 확인")
            continue
        if result.status == "success":
            detail_data = {**result.data, "law_refs": [ref for ref in result.sources if _verified(ref)]}
            try:
                detail = contracts.CalculationDetail.model_validate(detail_data)
            except ValidationError:
                response["missing_inputs"].append(f"{kind} 계산 결과 확인")
            else:
                response["calculations"].append(detail.model_dump())
        elif result.status in {"missing_input", "empty"}:
            response["missing_inputs"].extend(result.missing_inputs)
        else:
            response["missing_inputs"].append(f"{kind} 계산 확인")


def _extract_documents(payload: dict[str, Any], tools: dict[str, Any], confirmed: dict[str, Any],
                       response: dict[str, Any], cache_enabled: bool = False) -> dict[str, Any]:
    """M1 저장 ID만 M3에 전달하고 마스킹된 사실·점검 결과를 보존한다."""
    documents = {}
    for file_id in dict.fromkeys(payload.get("file_ids") or []):
        path = resolve_file(file_id)
        if path is None:
            response["missing_inputs"].append("업로드 파일 확인")
            continue
        try:
            # M1: reuse the upload-time masked result only for the real Tool registry.
            # Design reference: https://github.com/langchain-ai/langgraph (MIT); no source copied.
            extraction_started = perf_counter()
            cached = load_extraction(file_id, path) if cache_enabled else None
            if cached is None:
                fresh = tools["extract_document_facts"](file_id=file_id, file_path=str(path))
                document = _valid_result(fresh)
                if cache_enabled:
                    try:
                        save_extraction(file_id, path, document.model_dump())
                    except OSError:
                        pass
            else:
                document = _valid_result(cached)
            timing_logger.info("M1 document extraction cache=%s duration=%.3fs",
                        "hit" if cached is not None else "miss", perf_counter() - extraction_started)
        except Exception as exc:
            logger.error("문서 Tool 처리 실패: type=%s", type(exc).__name__)
            response["missing_inputs"].append("문서 분석 확인")
            continue
        # 일부 페이지만 실패한 경우 읽힌 사실과 Context를 버리지 않는다.
        usable = bool(document.data.get("facts") or any(document.data.get("masked_pages") or []))
        if not document.data.get("masked") or (document.status == "error" and not usable):
            response["missing_inputs"].append("문서 판독 실패: 파일 형식·OCR 환경을 확인하고 다시 업로드해 주세요.")
            continue
        documents[file_id] = document

        contract_review = document.data.get("contract_review") or {}
        if not isinstance(contract_review, dict):
            contract_review = {}
        template_candidates = contract_review.get("template_candidates") or []
        query = payload.get("question", "")
        template_id = None
        # 표현 기반 후보 하나만으로 확정하지 않는다. 기존 확인 필요 상태가 해제되고
        # 유일한 후보와 선택 프로필이 일치할 때만 검색 범위를 제한한다.
        if (contract_review.get("template_selection_requires_confirmation") is False
                and isinstance(template_candidates, list) and len(template_candidates) == 1
                and isinstance(template_candidates[0], dict)):
            profile = contract_review.get("template_profile")
            if (isinstance(profile, str) and profile and profile != "general"
                    and template_candidates[0].get("id") == profile):
                template_id = profile

        response["missing_inputs"].extend(document.missing_inputs)

        if (
            document.data.get("privacy_review_required")
            and confirmed.get("privacy_review_confirmed") is not True
        ):
            response["missing_inputs"].append("문서 개인정보 마스킹 수동 확인")

        document_response = {
            "file_id": file_id,
            "status": document.status,
            # 로컬 검색용 본문은 분석 API와 브라우저에 노출하지 않는다.
            **{key: value for key, value in document.data.items() if key != "masked_pages"},
            "missing_inputs": document.missing_inputs,
        }
        # M1은 M3 내부 필드를 보존하면서 사용자용 표시 이름을 함께 제공한다.
        from .display_language import field_label
        for fact in document_response.get("facts", []):
            if isinstance(fact, dict) and isinstance(fact.get("field"), str):
                fact["display_label"] = field_label(fact["field"])
        document_response["read_summary"] = {
            "text_locations": sum(bool(str(text).strip()) for text in document.data.get("masked_pages", [])),
            "total_locations": document.data.get("pages", 0),
            "fact_count": len(document.data.get("facts") or []),
            "partial": document.status == "error",
        }

        if isinstance(query, str) and query.strip():
            try:
                template_result = _valid_result(
                    tools["search_standard_templates"](
                        query=query,
                        template_id=template_id,
                        limit=5,
                    )
                )
            except Exception as exc:
                # 선택적 참고 서식 검색 실패가 이미 추출한 문서 사실을 지우지 않게 한다.
                logger.error("서식 검색 Tool 처리 실패: type=%s", type(exc).__name__)
                template_result = contracts.ToolResponse(
                    status="error", error="참고 서식 검색 결과를 확인하지 못했습니다.")
            document_response["template_search"] = template_result.model_dump()
            if template_result.status == "error":
                response["missing_inputs"].append("참고 서식 검색 확인")

        response["documents"].append(document_response)
        facts = document.data.get("facts", [])
        if not isinstance(facts, list):
            response["missing_inputs"].append("문서 사실 형식 확인")
            continue
        highlights = []
        for fact in facts[:20]:
            if not isinstance(fact, dict) or not isinstance(fact.get("raw_text"), str):
                continue
            highlights.append({
                "source_type": "pdf_row" if document.data.get("source_format") == "pdf" else "document_row",
                "raw_text": fact["raw_text"],
                "page": fact.get("page"),
                "badge": f"문서 사실 · {fact.get('field', '항목')}",
                "file_id": file_id,
                "location_basis": document.data.get("location_basis"),
            })
        response["summary_items"].append({
            "topic_id": 1000 + len(response["summary_items"]),
            "severity": "warning", "title": "문서에서 추출한 사실",
            "description": "자동 추출 결과입니다. 원본과 개인정보 마스킹을 확인하세요.",
            "law_refs": [], "source_highlights": highlights,
        })
    return documents


def run_agent(payload: dict[str, Any], registered_tools: dict[str, Any] | None = None,
              explanation_generator: Any = None, progress_callback: Any = None,
              action_selector: Any = None, trace_sink: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """기존 API 계약을 유지하며 M1 LangGraph를 실행한다."""
    # 설계 참고 (코드 복사 없음):
    # https://github.com/langchain-ai/retrieval-agent-template/blob/main/src/retrieval_graph/graph.py (MIT)
    from .workflow import run_workflow

    return run_workflow(payload, registered_tools, explanation_generator,
                        progress_callback=progress_callback, action_selector=action_selector,
                        trace_sink=trace_sink)
