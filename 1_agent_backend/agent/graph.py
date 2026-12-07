"""M2의 쟁점별 근거를 분석 API 응답으로 변환한다."""
from __future__ import annotations

import logging
from importlib import import_module
from typing import Any

from pydantic import ValidationError

from .tools import get_registered_tools
from .openai_explainer import generate_explanations
from ..api.file_store import resolve_file
from ..api.review_store import valid_review

contracts = import_module("1_agent_backend.schemas.contracts")
logger = logging.getLogger(__name__)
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
                       response: dict[str, Any]) -> dict[str, Any]:
    """M1 저장 ID만 M3에 전달하고 마스킹된 사실·점검 결과를 보존한다."""
    documents = {}
    for file_id in dict.fromkeys(payload.get("file_ids") or []):
        path = resolve_file(file_id)
        if path is None:
            response["missing_inputs"].append("업로드 파일 확인")
            continue
        try:
            document = _valid_result(tools["extract_document_facts"](
                file_id=file_id, file_path=str(path)
            ))
        except Exception as exc:
            logger.error("문서 Tool 처리 실패: type=%s", type(exc).__name__)
            response["missing_inputs"].append("문서 분석 확인")
            continue
        if document.status == "error" or not document.data.get("masked"):
            response["missing_inputs"].append("문서 분석 확인")
            continue
        documents[file_id] = document

        contract_review = document.data.get("contract_review") or {}
        template_candidates = contract_review.get("template_candidates") or []
        query = ""

        if template_candidates:
            query_parts = []

            for candidate in template_candidates:
                if isinstance(candidate, dict):
                    title = candidate.get("title")
                    if title:
                        query_parts.append(title)

            query = " ".join(query_parts).strip()

        response["missing_inputs"].extend(document.missing_inputs)

        if (
            document.data.get("privacy_review_required")
            and confirmed.get("privacy_review_confirmed") is not True
        ):
            response["missing_inputs"].append("문서 개인정보 마스킹 수동 확인")

        document_response = {
            "file_id": file_id,
            "status": document.status,
            **document.data,
            "missing_inputs": document.missing_inputs,
        }

        if query:
            template_result = _valid_result(
                tools["search_standard_templates"](
                    query=query,
                    limit=5,
                )
            )
            document_response["template_search"] = template_result.model_dump()

        response["documents"].append(document_response)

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
              explanation_generator: Any = None) -> dict[str, Any]:
    """검증된 근거만 P3에 전달하고 Tool 상태를 화면 상태로 변환한다."""
    response: dict[str, Any] = {
        "status": "failed", "summary_items": [], "issue_links": [], "calculations": [], "documents": [],
        "precedents": [], "missing_inputs": [], "disclaimer": DISCLAIMER,
    }
    reviewed = valid_review(payload.get("review_id"), payload) if payload.get("review_id") else False
    confirmed = (payload.get("confirmed_inputs") or {}) if reviewed else {}
    if payload.get("confirmed_inputs") and not reviewed:
        response["missing_inputs"].append("승인된 검토 기록 필요")
    elif payload.get("review_id") and not reviewed:
        response["missing_inputs"].append("검토 기록 만료·불일치")
    try:
        tools = registered_tools if registered_tools is not None else get_registered_tools()
        documents = _extract_documents(payload, tools, confirmed, response) if payload.get("file_ids") else {}
        question = payload.get("question", "")
        additional_note = payload.get("additional_note")
    
        search_issue = question
        if additional_note:
            search_issue = f"{question}\n추가 참고사항: {additional_note}"

        law = _valid_result(tools["search_law_articles"](
                issue=search_issue,
                reference_date=payload.get("reference_date", ""),
                categories=payload.get("categories", []),
                include_cases=True,
            ))
    except (ValueError, ValidationError, KeyError, TypeError) as exc:
        logger.error("법령 Tool 처리 실패: type=%s", type(exc).__name__)
        return response
    except Exception as exc:
        logger.error("법령 Tool 실행 실패: type=%s", type(exc).__name__)
        return response

    response["missing_inputs"].extend(law.missing_inputs)
    if law.status == "error":
        return response
    if law.status == "missing_input":
        response["status"] = "needs_input"
        return response

    issues = law.data.get("issue_links", [])
    if not isinstance(issues, list):
        return response
    for issue in issues:
        if not isinstance(issue, dict) or not isinstance(issue.get("issue_id"), int) or not issue.get("label"):
            return response
        safe_issue = {**issue, "law_refs": [ref for ref in issue.get("law_refs", []) if _verified(ref)]}
        response["issue_links"].append(safe_issue)
        response["summary_items"].append(_summary(safe_issue))
        for case in issue.get("precedents", []):
            if all(isinstance(case.get(key), str) and case[key] for key in ("case_no", "summary", "url")):
                if case not in response["precedents"]:
                    response["precedents"].append(case)

    if not response["summary_items"] and law.sources:
        refs = [ref for ref in law.sources if _verified(ref)]
        if refs:
            response["summary_items"].append({
                "topic_id": 1, "severity": "warning", "title": "관련 법령",
                "description": "기준일의 법령 근거와 사실관계를 확인하세요.",
                "law_refs": refs, "source_highlights": [],
            })

    

    if reviewed and not valid_review(payload.get("review_id"), payload):
        confirmed = {}
        response["missing_inputs"].append("검토 파일 변경·검토 기록 확인")
    _calculate_planned(payload, law, tools, documents, confirmed, response)
    if any(item["law_refs"] for item in response["summary_items"]):
        generator = explanation_generator or (generate_explanations if registered_tools is None else None)
        if generator is not None:
            try:
                descriptions = generator(response["summary_items"])
                for item in response["summary_items"]:
                    if item["topic_id"] in descriptions:
                        item["description"] = descriptions[item["topic_id"]]
            except Exception as exc:
                logger.error("OpenAI 설명 생성 실패: type=%s", type(exc).__name__)
                response["missing_inputs"].append("AI 설명 생성 확인")
    if law.data.get("warnings"):
        response["missing_inputs"].append("일부 법령·사례 조회 확인")
    if reviewed and not valid_review(payload.get("review_id"), payload):
        response["calculations"] = []
        response["missing_inputs"].append("검토 파일 변경·검토 기록 확인")
    response["missing_inputs"] = list(dict.fromkeys(response["missing_inputs"]))
    if law.status == "empty" and not response["summary_items"]:
        response["status"] = "needs_input" if response["missing_inputs"] else "out_of_scope"
    elif any(item["law_refs"] for item in response["summary_items"]):
        response["status"] = "partial" if response["missing_inputs"] else "completed"
    else:
        response["status"] = "partial" if law.status == "success" or response["summary_items"] else "out_of_scope"
    return response
