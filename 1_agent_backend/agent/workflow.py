"""M1 단일 Agent의 단계별 실행과 근거 검증 흐름."""
from __future__ import annotations

import logging
import os
import re
import unicodedata
from time import perf_counter
from functools import lru_cache
from typing import Any, TypedDict

from langgraph.graph import END, START, StateGraph

from .citation_guard import validate_response
from .matched_results import match_results
from .narrative_facts import extract_narrative_facts, find_fact_conflicts
from .openai_explainer import generate_explanations
from .tools import get_registered_tools
from .action_planner import choose_action
from .reference_guidance import verified_guidance
from .document_context import select_context, legal_search_terms, whole_document_terms, clarification_answered, clarification_skipped
from .weekly_wage_intent import detect as detect_weekly_wage, assess as assess_weekly_wage
from .question_skills import choose_skill, focused_query, select_issues, scope_verified, ambiguity_questions
from .display_language import followup_questions
from . import trace as trace_log
from .case_store import SQLiteCaseRepository, new_case
from .state import PendingQuestion
from .consultation import Understanding, masked_text, understand_case, merge_facts, merge_document_facts, clarification_slots
from ..api.file_store import authorized_file
from .law_query import build_law_query, allowed_categories
from .source_highlights import issue_highlights
from .policy import gate_options, escalation_reason, build_irac

# 현재 M1의 파일 접근·승인·계산 정책은 그대로 적용한다.
logger = logging.getLogger(__name__)
timing_logger = logging.getLogger("uvicorn.error")
MAX_TOOL_STEPS = 8
BUDGET_MESSAGE = "분석 단계 한도에 도달했습니다. 질문 범위를 좁혀 다시 요청해 주세요."


def _max_steps() -> int:
    """Tool 관찰 횟수 상한. 배포 없이 환경 변수로 줄일 수 있다."""
    try:
        return max(0, int(os.getenv("M1_MAX_TOOL_STEPS", MAX_TOOL_STEPS)))
    except (TypeError, ValueError):
        return MAX_TOOL_STEPS


class WorkflowState(TypedDict, total=False):
    payload: dict[str, Any]
    registered_tools: dict[str, Any] | None
    explanation_generator: Any
    response: dict[str, Any]
    reviewed: bool
    confirmed: dict[str, Any]
    tools: dict[str, Any]
    documents: dict[str, Any]
    source_text: str
    law: Any
    valid_issues: bool
    progress_callback: Any
    action_selector: Any
    next_action: str
    last_action: str
    law_attempts: int
    observations: list[dict[str, Any]]
    decisions: list[dict[str, str]]
    question_purpose: str
    document_context: list[dict[str, Any]]
    skill_context: dict[str, Any]
    mcp_lookup: dict[str, Any]
    request_intent: dict[str, Any] | None
    question_focus: dict[str, Any]
    run_id: str
    trace_sink: Any
    case: Any
    case_understanding: Any
    irac: list[dict[str, Any]]
    payslip_v2_ok: bool


def _load_case(state: WorkflowState) -> dict[str, Any]:
    payload = state["payload"]
    thread_id = payload.get("thread_id")
    case = SQLiteCaseRepository().load(thread_id) if thread_id else None
    if case is None:
        if thread_id or payload.get("case_id"):
            raise ValueError("Case is missing or expired")
        case = new_case()
    elif payload.get("case_id") and payload["case_id"] != case.case_id:
        raise ValueError("Case and thread do not match")
    if case.document_ids:
        tokens = payload.get("file_access_tokens") or {}
        valid_ids = [file_id for file_id in case.document_ids
                     if authorized_file(file_id, tokens.get(file_id)) is not None]
        stale = set(case.document_ids) - set(valid_ids)
        if stale:
            case = case.model_copy(deep=True)
            case.document_ids = valid_ids
            case.facts = {slot: fact for slot, fact in case.facts.items()
                          if not (fact.source == "document" and fact.evidence_ref and
                                  fact.evidence_ref.split(":", 1)[0] in stale)}
            case.document_slot_status = {
                slot: "failed" if status == "found" else status
                for slot, status in case.document_slot_status.items()}
            state["response"]["missing_inputs"].append("이전 상담 문서 접근 권한 또는 보관 기간 확인")
    return {"case": case, "last_action": "load_case"}


def _save_case(state: WorkflowState) -> dict[str, Any]:
    case = state["case"].model_copy(deep=True)
    payload = state["payload"]
    case.turn += 1
    case.reference_date = payload.get("reference_date") or case.reference_date
    case.reference_date_source = "user" if payload.get("reference_date") else case.reference_date_source
    case.document_ids = list(dict.fromkeys([*case.document_ids, *(payload.get("file_ids") or [])]))
    SQLiteCaseRepository().save(case)
    state["response"]["case_id"] = case.case_id
    state["response"]["thread_id"] = case.thread_id
    return {"case": case, "response": state["response"], "last_action": "save_case"}


def _case_understand(state: WorkflowState) -> dict[str, Any]:
    payload = state["payload"]
    current = payload.get("_latest_answer") or payload.get("question") or ""
    # Carry forward the active issue for short follow-ups without replacing the user's words.
    prior_focus = payload.get("_prior_focus") or {}
    if not prior_focus and state.get("case") and state["case"].active_issues:
        prior_issue = state["case"].active_issues[-1]
        prior_focus = _case_focus_for_issue(prior_issue)
    focus = state.get("question_focus") or {}
    if focus.get("skill") is None and prior_focus and re.fullmatch(r".{1,30}", str(current).strip()):
        focus = {**prior_focus, **focus, "skill": prior_focus.get("skill"),
                 "inherited_topic": True}
    understood = understand_case(unicodedata.normalize("NFKC", masked_text(str(current))),
                                 state["case"], focus)
    return {"case_understanding": understood}


def _merge_case(state: WorkflowState) -> dict[str, Any]:
    case = merge_facts(state["case"], state["case_understanding"])
    update: dict[str, Any] = {"case": case}
    if state["case_understanding"].new_topic and (state.get("question_focus") or {}).get("inherited_topic"):
        update["question_focus"] = {}
    return update


def _merge_documents(state: WorkflowState) -> dict[str, Any]:
    case = merge_document_facts(state["case"], state.get("documents") or {}, state["payload"].get("file_ids") or [])
    return {"case": case}


def _clarify_case(state: WorkflowState) -> dict[str, Any]:
    case = state["case"].model_copy(deep=True)
    response = state["response"]
    understanding = state.get("case_understanding") or Understanding()
    if case.conflicts:
        slot = case.conflicts[0]
        text = "앞서 알려주신 내용과 달라서 확인이 필요합니다. 어느 값이 맞나요?"
        questions = [(slot, text)] if case.pending_question and case.pending_question.asked_turn == case.turn + 1 else []
    else:
        questions = clarification_slots(case, understanding)
    existing = response.get("followup_questions") or []
    response["followup_questions"] = list(dict.fromkeys([*(text for _, text in questions), *existing]))[:2]
    if questions:
        case.stage = "FACT_FINDING"
        for slot, _ in questions:
            case.asked_slots[slot] = case.turn + 1
        case.pending_question = PendingQuestion(
            slot=questions[0][0], text=questions[0][1], asked_turn=case.turn + 1)
        if response.get("status") == "completed":
            response["status"] = "partial"
        if not response.get("answer") or "결론을 확인하지 못했습니다" in response["answer"]:
            response["answer"] = _conditional_answer(state, questions)
        else:
            response["answer"] = response["answer"].rstrip() + " " + " ".join(text for _, text in questions)
    elif case.turn:
        case.stage = "FOLLOW_UP"
    case.last_response_format = {"topic": (state.get("question_focus") or {}).get("skill"),
                                "full_review": bool((state.get("question_focus") or {}).get("full_review")),
                                "has_table": bool(response.get("calculations"))}
    return {"case": case, "response": response, "last_action": "clarify"}


def _case_focus_for_issue(issue: str) -> dict[str, Any]:
    from .question_skills import BY_NAME
    mapping = {"overtime_pay": "overtime", "annual_leave": "annual_leave",
               "unfair_dismissal": "dismissal", "wage_arrears": "wage",
               "contract_terms": "contract"}
    name = mapping.get(issue, issue)
    skill = BY_NAME.get(name)
    return {"skill": name, "topic": skill.label if skill else None} if skill else {}


def _conditional_answer(state: WorkflowState, questions: list[tuple[str, str]]) -> str:
    """Lead with the useful branch that verified law supports, then ask only blocking facts."""
    case = state.get("case")
    facts = getattr(case, "facts", {}) or {}
    question = state.get("question_purpose", "")
    if "regular_employee_count" in {slot for slot, _ in questions}:
        branch = ("상시 근로자 5명 이상이면 연장·야간·휴일 가산 규정이 적용될 수 있고, 5명 미만이면 해당 가산 규정은 적용되지 않습니다."
                  if any(term in question for term in ("연장", "야간", "휴일", "수당")) else
                  "해고 제한의 적용 여부는 사업장 규모에 따라 달라집니다. 5명 이상이면 구제신청 대상이 될 수 있고, 5명 미만이면 적용 범위가 다릅니다.")
        return branch + " " + " ".join(text for _, text in questions)
    if "hourly_wage" in {slot for slot, _ in questions}:
        return "근무시간과 연장·휴일·야간 시간은 먼저 분류할 수 있고, 금액은 통상시급을 적용해 계산합니다. " + " ".join(text for _, text in questions)
    issue = (state.get("response", {}).get("matched_issues") or [{}])[0]
    reason = (issue.get("assessment") or {}).get("reason")
    lead = reason or "확인된 범위에서는 적용 조건에 따라 결론이 달라질 수 있습니다."
    return lead + (" " + " ".join(text for _, text in questions) if questions else "")


def _emit(state: WorkflowState, stage: str, status: str, message: str) -> None:
    """Expose only predefined progress labels, never private text or chain of thought."""
    callback = state.get("progress_callback")
    if callback is not None:
        try:
            callback({"stage": stage, "status": status, "message": message})
        except Exception:
            logger.warning("진행 이벤트 전송 실패")


def _prepare(state: WorkflowState) -> dict[str, Any]:
    from . import graph as existing

    payload = state["payload"]
    response = {
        "status": "failed", "summary_items": [], "issue_links": [], "calculations": [], "documents": [],
        "precedents": [], "missing_inputs": [], "matched_issues": [], "highlight_text": "",
        "narrative_facts": [], "fact_conflicts": [], "overall_assessment": "needs_review",
        "matched_concepts": [], "answer": "", "reference_guidance": [],
        "question_focus": {}, "followup_questions": [], "assumed_conditions": [],
        "disclaimer": existing.DISCLAIMER,
    }
    reviewed = existing.valid_review(payload.get("review_id"), payload) if payload.get("review_id") else False
    confirmed = (payload.get("confirmed_inputs") or {}) if reviewed else {}
    if payload.get("confirmed_inputs") and not reviewed:
        response["missing_inputs"].append("승인된 검토 기록 필요")
    elif payload.get("review_id") and not reviewed:
        response["missing_inputs"].append("검토 기록 만료·불일치")
    try:
        tools = state.get("registered_tools")
        if tools is None:
            tools = get_registered_tools()
    except Exception as exc:
        logger.error("Tool 등록 실패: type=%s", type(exc).__name__)
        tools = {}
    _emit(state, "request", "completed", "질문과 파일 접근 권한을 확인했습니다.")
    return {"response": response, "reviewed": reviewed, "confirmed": confirmed,
            "tools": tools, "law_attempts": 0, "observations": [], "decisions": [],
            "last_action": "prepare"}


def _understand(state: WorkflowState) -> dict[str, Any]:
    """M1: 질문 목적을 보존하고 빈 질문은 법령 조회 전에 추가 입력을 요청한다."""
    question = unicodedata.normalize("NFKC", masked_text(str(state["payload"].get("question") or ""))).strip()
    if not question:
        state["response"]["missing_inputs"].append("어떤 내용을 확인하고 싶은지 질문을 입력해 주세요.")
        state["response"]["status"] = "needs_input"
        return {"question_purpose": "", "valid_issues": False, "last_action": "understand",
                "response": state["response"]}
    # M1 질문 스킬은 실행 절차만 고른다. 현장어 근거는 기존 M2 Tool에서 조회한다.
    focus = choose_skill(question, state["payload"].get("_prior_focus"))
    skill_context = {}
    skill_tool = state.get("tools", {}).get("retrieve_workplace_skill")
    if skill_tool is not None:
        try:
            found = skill_tool(question, state["payload"].get("reference_date") or state["case"].reference_date or "")
            if found.get("status") == "success" and isinstance(found.get("data"), dict):
                skill_context = found["data"]
        except (TypeError, ValueError, OSError) as exc:
            logger.warning("현장 용어 자료 조회 실패: type=%s", type(exc).__name__)
    observations = [*state.get("observations", [])]
    if skill_context.get("matches"):
        observations.append({"tool": "retrieve_workplace_skill", "status": "success"})
    request_intent = detect_weekly_wage(question, masked_text(str(state["payload"].get("additional_note") or "")))
    if focus.get("skill"):
        observations.append({"tool": "question_skill", "status": focus["skill"]})
    return {"question_purpose": question, "request_intent": request_intent,
            "question_focus": focus,
            "skill_context": skill_context,
            "observations": observations, "last_action": "understand"}


def _documents(state: WorkflowState) -> dict[str, Any]:
    from . import graph as existing

    payload, response = state["payload"], state["response"]
    _emit(state, "documents", "running", "문서에서 확인할 사실을 정리하고 있습니다.")
    try:
        documents = existing._extract_documents(payload, state["tools"], state["confirmed"], response,
                                                cache_enabled=state.get("registered_tools") is None) \
            if payload.get("file_ids") else {}
    except Exception as exc:
        logger.error("문서 Tool 처리 실패: type=%s", type(exc).__name__)
        _emit(state, "documents", "failed", "문서 사실 확인에 실패했습니다.")
        return {"documents": {}, "response": response, "valid_issues": False,
                "last_action": "documents", "observations": [{"tool": "extract_document_facts", "status": "error"}]}
    _emit(state, "documents", "completed", "문서에서 확인할 사실을 정리했습니다.")
    if state.get("request_intent"):
        # M3의 사람별 근무 행이 없으면 총임금과 시간을 추정하지 않는다.
        assess_weekly_wage(state["request_intent"], documents, response, bool(payload.get("file_ids")))
        context = []
    else:
        focus = state.get("question_focus") or {}
        context = select_context(focused_query(state.get("question_purpose", ""), focus), documents, focus)
    return {"documents": documents, "document_context": context,
            "response": response, "valid_issues": True,
            "last_action": "documents", "observations": [{"tool": "extract_document_facts",
                                                       "status": "success" if documents else "empty"}]}


def _decide(state: WorkflowState) -> dict[str, Any]:
    """Choose M2/M3 work from the last observation; retry only once on an empty law result."""
    last = state.get("last_action")
    law = state.get("law")
    status = law.status if law is not None else "none"
    attempts = state.get("law_attempts", 0)
    if len(state.get("observations") or []) >= _max_steps():
        # 단계 한도를 넘기면 새 조회를 열지 않는다. 확인된 근거만 남기고 멈춘다.
        response = state["response"]
        if BUDGET_MESSAGE not in response["missing_inputs"]:
            response["missing_inputs"].append(BUDGET_MESSAGE)
        if response.get("status") in {"failed", ""}:
            response["status"] = "needs_input"
        action = "assemble" if law is not None else "finish"
        _emit(state, "decision", "completed", "확인된 범위에서 분석을 멈췄습니다.")
        decisions = [*state.get("decisions", []), {"action": action, "reason_code": "budget"}]
        return {"next_action": action, "response": response, "decisions": decisions}
    plan = law.data.get("analytics_plan") if law is not None and isinstance(law.data, dict) else None
    has_plan = isinstance(plan, dict) and bool(plan.get("calculations"))
    reviewed = bool(state.get("reviewed"))
    if state.get("request_intent"):
        options, fallback = ["finish"], "finish"
    elif not state.get("tools") or state.get("valid_issues") is False:
        options, fallback = ["finish"], "finish"
    elif last == "documents" and state["payload"].get("file_ids") and not state.get("documents"):
        state["response"]["status"] = ("failed" if any(
            "문서 판독 실패" in item for item in state["response"]["missing_inputs"])
            else "needs_input")
        options, fallback = ["finish"], "finish"
    elif last == "documents":
        options, fallback = ["laws"], "laws"
    elif last == "laws" and status == "empty" and attempts < 2:
        options, fallback = ["laws", "assemble"], "laws"
    elif last == "laws" and status in {"success", "empty"}:
        options, fallback = ["assemble"], "assemble"
    elif last == "laws" and status == "error" and isinstance(law.data.get("issue_links"), list) and law.data["issue_links"]:
        # M2 can identify topics even when official lookup fails. Preserve those
        # topics and document checks, while keeping all legal conclusions pending.
        options, fallback = ["assemble"], "assemble"
    elif last == "assemble" and has_plan and reviewed:
        options, fallback = ["calculate", "explain"], "calculate"
    elif last == "assemble" and has_plan:
        # M3 checks missing approvals/inputs; M1 never forwards unreviewed document values.
        options, fallback = ["calculate"], "calculate"
    elif last == "assemble":
        options, fallback = ["explain"], "explain"
    elif last == "calculate":
        options, fallback = ["explain"], "explain"
    else:
        options, fallback = ["finish"], "finish"
    verified_refs = any(ref.get("verified") == "verified"
                        for item in state["response"].get("summary_items", [])
                        for ref in item.get("law_refs", []) if isinstance(ref, dict))
    options, fallback, gate_reason = gate_options(
        options=options, fallback=fallback, law_status=status, has_plan=has_plan,
        reviewed=reviewed, wants_amount=bool((state.get("question_focus") or {}).get("wants_amount")),
        has_verified_refs=verified_refs)
    selector = state.get("action_selector")
    if selector is not None:
        proposed = selector(options, status, has_plan, reviewed, attempts)
        action = proposed if proposed in options else fallback
        reason = gate_reason or ("retry" if action == "laws" and attempts else "calculate" if action == "calculate" else "lookup" if action == "laws" else "enough")
    elif state.get("registered_tools") is None:
        decision = choose_action(options, law_status=status, has_plan=has_plan,
                                 reviewed=reviewed, retry_count=attempts, fallback=fallback)
        action, reason = decision.action, decision.reason_code
    else:
        action = fallback
        reason = gate_reason or ("retry" if action == "laws" and attempts else "calculate" if action == "calculate" else "lookup" if action == "laws" else "enough")
    labels = {"laws": "관련 법령 Tool을 선택했습니다.", "assemble": "조회 결과를 확인했습니다.",
              "calculate": "계산 가능 조건 확인 Tool을 선택했습니다.",
              "explain": "확인된 근거로 설명을 정리합니다.", "finish": "추가 확인 필요 여부를 판단했습니다."}
    _emit(state, "decision", "completed", labels[action])
    decisions = [*state.get("decisions", []), {"action": action, "reason_code": reason}]
    return {"next_action": action, "response": state["response"], "decisions": decisions}


def _route_decision(state: WorkflowState) -> str:
    return state["next_action"]


def _route_contract_review(state: WorkflowState) -> str:
    from .contract_review import is_request
    return "contract_review" if is_request(state.get("question_purpose", ""),
        state.get("documents") or {}, state.get("question_focus") or {}) else "decide"


def _route_payslip_review(state: WorkflowState) -> str:
    from .payslip_review_v2 import eligible
    try:
        return "payslip_review_v2" if eligible(state) else "case_understand"
    except Exception:
        logger.exception("임금명세서 V2 분기 실패; 기존 경로 사용")
        return "case_understand"


def _route_document_comparison(state: WorkflowState) -> str:
    from .contract_payslip_comparison import eligible
    return "document_comparison" if eligible(state) else "payslip_route"


def _document_comparison(state: WorkflowState) -> dict[str, Any]:
    from .contract_payslip_comparison import review
    return {"response": review(state), "last_action": "document_comparison"}


def _payslip_review_v2(state: WorkflowState) -> dict[str, Any]:
    from .payslip_review_v2 import review
    try:
        return {"response": review(state), "payslip_v2_ok": True, "last_action": "payslip_review_v2"}
    except Exception:
        logger.exception("임금명세서 V2 점검 실패; 기존 경로 사용")
        return {"payslip_v2_ok": False, "last_action": "documents"}


def _contract_review(state: WorkflowState) -> dict[str, Any]:
    from .contract_review import evaluate
    result = evaluate(state["documents"], state["payload"].get("reference_date") or "")
    response = state["response"]
    response["contract_review"] = result
    response["status"] = "completed"
    lines = [result["verdict"]]
    lines.extend(f"[{item['level']}] {item['item']}: {item['reason']}" for item in result["issues"][:5])
    if result["ok_items"]:
        lines.append("정상: " + ", ".join(result["ok_items"]))
    if result["follow_up"]:
        lines.append(result["follow_up"])
    response["answer"] = "\n".join(lines[:8])
    response["matched_issues"] = []
    law_tool = state.get("tools", {}).get("search_law_articles")
    if law_tool:
        for index, query in enumerate(("근로기준법 제17조 근로조건 명시", "최저임금법 최저임금", "근로기준법 제54조 제55조 휴게 휴일"), 1):
            try:
                law = law_tool(issue=query, reference_date=state["payload"].get("reference_date") or "",
                               categories=allowed_categories(state["payload"].get("categories")), include_cases=False)
                data = law.get("data") or {}
                refs = [ref for issue in data.get("issue_links", []) for ref in issue.get("law_refs", [])
                        if ref.get("verified") == "verified"]
                response["matched_issues"].append({"issue_id": index, "title": query, "law_refs": refs})
                result["details"]["laws"].extend(refs)
            except (TypeError, ValueError, OSError, KeyError):
                logger.warning("계약서 검토 법령 조회 실패: issue=%s", index)
    return {"response": response, "last_action": "contract_review"}


def _laws(state: WorkflowState) -> dict[str, Any]:
    from . import graph as existing

    payload, response = state["payload"], state["response"]
    question = payload.get("question", "")
    note = payload.get("additional_note")
    source_text = f"{question}\n추가 참고사항: {note}" if note else question
    response["highlight_text"] = source_text
    response["narrative_facts"] = extract_narrative_facts(source_text)
    focus = state.get("question_focus") or {}
    attempts = state.get("law_attempts", 0) + 1
    case = state["case"]
    understood = state.get("case_understanding") or Understanding()
    masked_question = state.get("question_purpose") or masked_text(str(question))
    search_issue = build_law_query(case=case, current_issues=understood.issue_candidates,
                                   focus=focus, masked_question=masked_question,
                                   masked_note=masked_text(str(note or "")),
                                   document_context=state.get("document_context") or [],
                                   documents=state.get("documents") or {},
                                   skill_context=state.get("skill_context") or {},
                                   retry_count=attempts - 1)
    reference_date = payload.get("reference_date") or case.reference_date or ""
    _emit(state, "laws", "running", "관련 법령·판례를 조회하고 있습니다." if attempts == 1 else "조회 결과가 부족해 법령을 다시 확인하고 있습니다.")
    started = perf_counter()
    try:
        law = existing._valid_result(state["tools"]["search_law_articles"](
            issue=search_issue, reference_date=reference_date,
            categories=allowed_categories(payload.get("categories")), include_cases=True))
    except Exception as exc:
        logger.error("법령 Tool 처리 실패: type=%s", type(exc).__name__)
        response["missing_inputs"].append("법령·판례 조회 실패: 서버 설정 또는 연결 상태 확인")
        _emit(state, "laws", "failed", "법령 조회에 실패했습니다.")
        return {"law": None, "response": response, "source_text": source_text,
                "law_attempts": attempts, "last_action": "laws"}
    finally:
        timing_logger.info("M1 law lookup duration=%.3fs", perf_counter() - started)
    response["missing_inputs"].extend(law.missing_inputs)
    if law.status == "error":
        response["missing_inputs"].append("법령·판례 조회 실패: 서버 설정 또는 연결 상태 확인")
        if "LAW_API_OC" in (law.error or ""):
            response["missing_inputs"].append("법령 조회 설정 필요: LAW_API_OC를 루트 .env 또는 2_data_search/.env에 설정하세요.")
    elif law.status == "missing_input":
        response["status"] = "needs_input"
    _emit(state, "laws", "completed" if law.status in {"success", "empty"} else "failed",
          "법령 조회 결과를 확인했습니다." if law.status == "success" else
          "조회 결과가 부족해 다음 행동을 판단합니다." if law.status == "empty" else "법령 조회 조건을 확인해야 합니다.")
    observations = [*state.get("observations", []), {"tool": "search_law_articles", "status": law.status}]
    return {"law": law, "response": response, "source_text": source_text,
            "law_attempts": attempts, "last_action": "laws", "observations": observations}


def _assemble(state: WorkflowState) -> dict[str, Any]:
    from . import graph as existing

    response, law = state["response"], state["law"]
    issues = law.data.get("issue_links", [])
    if not isinstance(issues, list):
        return {"response": response, "valid_issues": False, "last_action": "assemble"}
    focus = state.get("question_focus") or {}
    selected = select_issues(focus, issues)
    if issues and not selected:
        response.setdefault("missing_inputs", []).append("질문한 항목에 맞는 법령 쟁점을 확인하지 못했습니다.")
    issues = selected
    for issue in issues:
        if not isinstance(issue, dict) or not isinstance(issue.get("issue_id"), int) or not issue.get("label"):
            return {"response": response, "valid_issues": False, "last_action": "assemble"}
        safe_issue = {**issue, "law_refs": [ref for ref in issue.get("law_refs", []) if existing._verified(ref)],
                      "highlights": issue_highlights(issue, state.get("source_text") or "", focus)}
        try:
            safe_issue["concept_ids"] = state["tools"]["map_law_issue"](safe_issue)
        except (KeyError, TypeError, ValueError):
            safe_issue["concept_ids"] = []
        response["issue_links"].append(safe_issue)
        summary = existing._summary(safe_issue)
        response["summary_items"].append(summary)
        # M1: M2가 반환한 필수 사실 질문을 기존 세션 이어가기 API에 전달한다.
        user_text = state.get("source_text") or state.get("payload", {}).get("question", "")
        payload = state.get("payload") or {}
        latest = payload.get("_latest_answer") or ""
        asked = set(payload.get("_asked_clarifications") or [])
        turn_count = int(payload.get("_clarify_turn_count") or 0)
        for question in safe_issue.get("clarifications", []):
            if not isinstance(question, str) or not question.strip():
                continue
            question = question.strip()
            # M1: '모름'은 사실 확인으로 취급하지 않고 잠정 조건에 남긴다.
            if clarification_skipped(latest) or question in asked or turn_count >= 2:
                if not clarification_answered(question, state.get("documents") or {}, user_text,
                                              recognize_skip=False):
                    response["assumed_conditions"].append(question)
                    summary.setdefault("assumed_conditions", []).append(question)
            elif not clarification_answered(question, state.get("documents") or {}, user_text):
                response["missing_inputs"].append(question)
        for case in issue.get("precedents", []):
            if isinstance(case, dict) and all(isinstance(case.get(k), str) and case[k]
                                              for k in ("case_no", "summary", "url")):
                if case not in response["precedents"]:
                    response["precedents"].append(case)
    # 질문과 연결되지 않은 조문만으로 요약을 만들지 않는다.
    if not response["summary_items"] and law.sources and (not focus.get("skill") or focus.get("full_review")):
        refs = [ref for ref in law.sources if existing._verified(ref)]
        if refs:
            response["summary_items"].append({
                "topic_id": 1, "severity": "warning", "title": "관련 법령",
                "description": "기준일의 법령 근거와 사실관계를 확인하세요.",
                "law_refs": refs, "source_highlights": [],
            })
    law_concepts = {
        concept for issue in response["issue_links"]
        for concept in issue.get("concept_ids", [])
    }
    document_concepts = set()
    for document in response["documents"]:
        facts = document.get("facts", [])
        if not isinstance(facts, list):
            continue
        try:
            mapped = state["tools"]["map_document_facts"](facts)
        except (KeyError, TypeError, ValueError):
            mapped = facts
        if document.get("kind") != "contract":
            # 제17조 기재 후보는 계약서에서만 교집합에 사용한다.
            mapped = [{**fact, "concept_ids": [concept for concept in fact.get("concept_ids", [])
                        if concept != "contract_terms"]} if isinstance(fact, dict) else fact
                      for fact in mapped]
        document["facts"] = mapped
        document_concepts.update(
            concept for fact in mapped if isinstance(fact, dict)
            for concept in fact.get("concept_ids", [])
        )
        details = document.get("statement_details") or {}
        if isinstance(details, dict):
            from .term_mapping import map_statement_details
            document["mapped_statement_items"] = map_statement_details(details)
            document_concepts.update(
                concept for item in document["mapped_statement_items"]
                for concept in item["concept_ids"]
            )
    response["matched_concepts"] = sorted(law_concepts & document_concepts)
    response.setdefault("missing_inputs", []).extend(ambiguity_questions(focus, response["documents"]))
    _emit(state, "observation", "completed", "조회 결과와 문서 사실을 대조했습니다.")
    return {"response": response, "valid_issues": True, "last_action": "assemble"}


def _calculate(state: WorkflowState) -> dict[str, Any]:
    from . import graph as existing

    payload, response = state["payload"], state["response"]
    confirmed = state["confirmed"]
    if state["reviewed"] and not existing.valid_review(payload.get("review_id"), payload):
        confirmed = {}
        response["missing_inputs"].append("검토 파일 변경·검토 기록 확인")
    _emit(state, "calculation", "running", "계산 가능 조건을 확인하고 있습니다.")
    existing._calculate_planned(payload, state["law"], state["tools"],
                                state["documents"], confirmed, response)
    if not state["reviewed"]:
        response["calculations"] = []
    _emit(state, "calculation", "completed", "계산 결과와 부족한 조건을 확인했습니다.")
    observations = [*state.get("observations", []),
                    {"tool": "calculate_labor", "status": "success" if response["calculations"] else "missing_input"}]
    return {"response": response, "confirmed": confirmed, "last_action": "calculate",
            "observations": observations}


def _explain(state: WorkflowState) -> dict[str, Any]:
    response = state["response"]
    _emit(state, "explanation", "running", "확인된 근거를 바탕으로 설명을 정리하고 있습니다.")
    if any(item["law_refs"] for item in response["summary_items"]):
        generator = state.get("explanation_generator") or (
            generate_explanations if state.get("registered_tools") is None else None)
        if generator is not None:
            started = perf_counter()
            try:
                descriptions = generator(response["summary_items"])
                for item in response["summary_items"]:
                    if item["topic_id"] in descriptions:
                        item["description"] = descriptions[item["topic_id"]]
            except Exception as exc:
                logger.error("OpenAI 설명 생성 실패: type=%s", type(exc).__name__)
                response["missing_inputs"].append("AI 설명 생성 확인")
            finally:
                timing_logger.info("M1 explanation duration=%.3fs", perf_counter() - started)
    _emit(state, "explanation", "completed", "근거 설명을 정리했습니다.")
    return {"response": response, "last_action": "explain"}


def _match(state: WorkflowState) -> dict[str, Any]:
    from . import graph as existing

    response, law = state["response"], state["law"]
    payload = state["payload"]
    if law.data.get("warnings"):
        response["missing_inputs"].append("일부 법령·사례 조회 확인")
    if state["reviewed"] and not existing.valid_review(payload.get("review_id"), payload):
        response["calculations"] = []
        response["missing_inputs"].append("검토 파일 변경·검토 기록 확인")
    response["fact_conflicts"] = find_fact_conflicts(response["narrative_facts"], response["documents"])
    if response["fact_conflicts"]:
        response["missing_inputs"].append("사용자 설명과 문서 수치가 다릅니다. 원본과 대상 기간을 확인하세요.")
    response["matched_issues"] = match_results(
        response["issue_links"], response["summary_items"], response["documents"],
        response["calculations"], state["source_text"], response["narrative_facts"],
        response["fact_conflicts"])
    if law.status == "error":
        for issue in response["matched_issues"]:
            issue["assessment"] = {"status": "needs_review", "label": "법령 조회 확인 필요",
                                   "reason": "문서 판독 결과는 보존했지만 공식 법령 조회를 완료하지 못했습니다. 설정·연결 상태를 확인한 뒤 다시 분석하세요."}
    focus = state.get("question_focus") or {}
    # 유사도는 문서 후보 순위용이다. 금액 질문에는 원문 위치와 동일 대상·기간을 따로 검증한다.
    if focus.get("wants_amount") and (focus.get("person") or focus.get("period")):
        for issue in response["matched_issues"]:
            verified, missing = scope_verified(focus, issue.get("document_evidence", []))
            if not verified:
                response["missing_inputs"].extend(missing)
                issue["calculations"] = []
                issue["assessment"] = {"status": "needs_review", "label": "대상·기간 근거 확인 필요",
                                       "reason": "요청한 대상자·기간과 문서 원문 근거를 함께 확인해야 합니다."}
        if any(issue.get("assessment", {}).get("label") == "대상·기간 근거 확인 필요"
               for issue in response["matched_issues"]):
            response["calculations"] = []
    assessments = [item["assessment"]["status"] for item in response["matched_issues"]]
    response["overall_assessment"] = (
        "issue_suspected" if "issue_suspected" in assessments else
        "needs_review" if "needs_review" in assessments or not assessments or
        response["fact_conflicts"] or
        any(doc.get("kind") == "unknown" or doc.get("status") != "success"
            for doc in response["documents"]) else "no_issue_found")
    response["missing_inputs"] = list(dict.fromkeys(response["missing_inputs"]))
    if law.status == "empty" and not response["summary_items"]:
        response["status"] = "needs_input" if response["missing_inputs"] else "out_of_scope"
    elif any(item["law_refs"] for item in response["summary_items"]):
        response["status"] = "partial" if response["missing_inputs"] or response["assumed_conditions"] else "completed"
    else:
        response["status"] = "partial" if law.status == "success" or response["summary_items"] else "out_of_scope"
    _emit(state, "matching", "completed", "문서 사실과 법령 근거를 연결했습니다.")
    return {"response": response, "last_action": "match"}


def _reference(state: WorkflowState) -> dict[str, Any]:
    """M1: 설명을 요구한 질문에서만 회시집을 검색하고 원문을 검증한다."""
    response = state["response"]
    question = state.get("question_purpose", "")
    wants_explanation = any(word in question for word in
                            ("왜", "어떻게", "설명", "사례", "예시", "해석", "판단", "질의회시", "회시"))
    if not wants_explanation or not response.get("summary_items"):
        return {"last_action": "reference"}
    lookup = state.get("tools", {}).get("search_reference_guidance")
    if lookup is None:
        return {"last_action": "reference"}
    _emit(state, "reference", "running", "보충 설명에 맞는 질의회시를 찾고 있습니다.")
    try:
        candidates = lookup(question, limit=1)
        if not isinstance(candidates, list):
            raise ValueError("reference Tool result must be a list")
        response["reference_guidance"] = [item for item in candidates
                                          if isinstance(item, dict) and verified_guidance(item)]
        status = "success" if response["reference_guidance"] else "empty"
    except Exception as exc:
        logger.error("질의회시집 검색 실패: type=%s", type(exc).__name__)
        status = "error"
    _emit(state, "reference", "completed" if status != "error" else "failed",
          "질의회시집의 원문 위치를 확인했습니다." if status == "success" else "보충 자료 없이 확인된 근거로 답변합니다.")
    return {"response": response, "last_action": "reference",
            "observations": [*state.get("observations", []),
                             {"tool": "search_reference_guidance", "status": status}]}


def _mcp(state: WorkflowState) -> dict[str, Any]:
    """M2가 검증한 조문만 MCP 원문으로 추가 조회한다. 실패해도 M2 근거는 유지한다."""
    # 주입된 테스트/Mock Tool 경로에서는 실제 외부 MCP 프로세스를 실행하지 않는다.
    if state.get("registered_tools") is not None:
        return {"last_action": "mcp"}
    question = state.get("question_purpose", "")
    if not (state.get("skill_context", {}).get("matches") or
            any(word in question for word in ("원문", "조문", "법령", "법률", "근거"))):
        return {"last_action": "mcp"}
    lookup = state.get("tools", {}).get("lookup_law_with_mcp")
    refs = [ref for item in state["response"].get("summary_items", [])
            for ref in item.get("law_refs", []) if ref.get("verified") == "verified"]
    if lookup is None or not refs:
        return {"last_action": "mcp"}
    ref = refs[0]
    try:
        result = lookup(ref["law"], ref["article"],
                        state["payload"].get("reference_date") or state["case"].reference_date or "")
        status = result.get("status", "error")
    except (KeyError, TypeError, ValueError, OSError) as exc:
        logger.warning("MCP 보충 조회 실패: type=%s", type(exc).__name__)
        status, result = "error", {}
    return {"mcp_lookup": result.get("data", {}) if status == "success" else {},
            "last_action": "mcp", "observations": [*state.get("observations", []),
                                                 {"tool": "lookup_law_with_mcp", "status": status}]}


def _answer(state: WorkflowState) -> dict[str, Any]:
    """질문한 쟁점의 짧은 결론을 내고 법령·문서·회시 근거는 별도 필드에 둔다."""
    response = state["response"]
    focus = state.get("question_focus") or {}
    role = getattr(state.get("case"), "user_role", "unknown")
    issues_for_irac = response.get("matched_issues") or response.get("issue_links") or []
    irac = build_irac(issues=issues_for_irac, role=role,
                      has_calculation=bool(response.get("calculations")))
    question = state.get("question_purpose", "")
    law_status = state.get("law").status if state.get("law") is not None else "none"
    escalation = escalation_reason(response=response, question=question, law_status=law_status)
    if escalation:
        response["escalation_code"] = escalation
    if (focus.get("skill") == "work_hours" and not focus.get("full_review") and
            not focus.get("wants_amount") and
            re.search(r"알려|몇\s*(?:시|시간)|적혀|기재", state.get("question_purpose", "")) and
            not re.search(r"위법|적법|법령|준수|초과|문제|판단", state.get("question_purpose", ""))):
        found = [(document, fact) for document in response.get("documents") or []
                 if document.get("kind") == "contract"
                 for fact in document.get("facts") or []
                 if fact.get("field") == "work_hours" and
                 re.fullmatch(r"\d{2}:\d{2}~\d{2}:\d{2}", str(fact.get("value", "")))]
        if len(found) == 1:
            document, work = found[0]
            answer = f"계약서의 소정근로시간은 {work['value']}로 적혀 있습니다."
            breaks = [fact for fact in document.get("facts") or []
                      if fact.get("field") == "break_time" and
                      re.fullmatch(r"\d{2}:\d{2}~\d{2}:\d{2}", str(fact.get("value", "")))]
            if len(breaks) == 1:
                answer += f" 휴게시간은 {breaks[0]['value']}입니다."
            if work.get("needs_review") or any(item.get("needs_review") for item in breaks):
                answer += " 자동 추출값이므로 원본과 대조해 주세요."
            if role == "employer":
                answer = "사업주 관점에서 보면 " + answer
            response["answer"] = answer
            return {"response": response, "irac": irac, "last_action": "answer"}
    issues = response.get("matched_issues") or []
    if not issues:
        response["answer"] = ("첨부 문서의 판독 결과는 보존했지만 질문한 항목의 결론은 확인하지 못했습니다."
                              if response.get("documents") else "질문한 항목의 결론을 확인하지 못했습니다.")
        return {"response": response, "irac": irac, "last_action": "answer"}
    chosen = issues if focus.get("full_review") else issues[:1]
    conclusions = []
    for issue in chosen:
        assessment = issue.get("assessment") or {}
        calculations = issue.get("calculations") or []
        amount = next((calc.get("expected_amount") for calc in calculations
                       if isinstance(calc.get("expected_amount"), (int, float))), None)
        if amount is not None and assessment.get("status") != "needs_review":
            conclusion = f"{issue.get('title', '요청한 항목')}의 확인된 계산액은 {amount:,.0f}원입니다."
        elif focus.get("wants_amount"):
            conclusion = f"{issue.get('title', '요청한 항목')}의 금액은 현재 자료로 확정할 수 없습니다."
        else:
            conclusion = f"{issue.get('title', '요청한 항목')}: {assessment.get('reason') or '적용 조건을 확인해야 합니다.'}"
        # 설명 모델이 미확인 조건별 분기를 작성했다면 최종 답변에도 전달한다.
        # matched_issues.description은 검증된 조문과 가정 조건으로 만든 요약이다.
        description = issue.get("description") or ""
        if response.get("assumed_conditions") and description and description not in conclusion:
            conclusion += " " + description
        conclusions.append(conclusion)
    response["answer"] = " ".join(conclusions)
    if role == "worker" and response["answer"]:
        response["answer"] += " 증빙 자료를 보관하고 사실관계를 확인해 두세요."
    elif role == "employer" and response["answer"]:
        response["answer"] = "사업주 관점에서 안내하면, " + response["answer"] + " 관련 절차와 기록을 점검하세요."
    if response.get("assumed_conditions"):
        response["answer"] += " 미확인 조건을 기본 가정으로 둔 1차 판단입니다. 해당 조건의 실제 값에 따라 결론이 달라질 수 있습니다."
    return {"response": response, "irac": irac, "last_action": "answer"}


def _document_read_note(response: dict[str, Any]) -> str:
    documents = response.get("documents") or []
    if not documents:
        return ""
    count = sum(len(doc.get("facts") or []) for doc in documents)
    return (f"첨부 문서 {len(documents)}개의 판독 결과를 보존했습니다. "
            f"자동으로 구조화한 항목은 {count}개이며 문서의 기재 점검과 원문을 확인할 수 있습니다. ")


def _validate(state: WorkflowState) -> dict[str, Any]:
    _emit(state, "validation", "running", "출처와 인용을 검증하고 있습니다.")
    response = validate_response(state["response"])
    # M1: 검증 실패한 설명만 안전한 문장으로 교체한 뒤 답변을 다시 합성한다.
    if response.get("status") == "partial" and any(
            text in response.get("missing_inputs", []) for text in
            ("AI 설명의 법령·판례 인용 확인", "AI 설명의 출처·수치 확인")):
        response = _answer({**state, "response": response})["response"]
    # 원문 위치가 사라졌거나 변경된 회시는 답변과 출처에서 함께 제거한다.
    valid = [item for item in response.get("reference_guidance", []) if verified_guidance(item)]
    if len(valid) != len(response.get("reference_guidance", [])):
        response["reference_guidance"] = valid
        response = _answer({**state, "response": response})["response"]
    _emit(state, "validation", "completed", "확인된 결과를 최종 검토했습니다.")
    return {"response": response, "last_action": "validate"}


def _finish(state: WorkflowState) -> dict[str, Any]:
    response = state["response"]
    response["question_focus"] = state.get("question_focus") or {}
    response["followup_questions"] = list(dict.fromkeys([
        *(response.get("followup_questions") or []),
        *followup_questions(response.get("missing_inputs", [])),
    ]))[:2]
    if response.get("documents") and not response.get("answer"):
        response["answer"] = (_document_read_note(response) +
                              "법령 조회·분석을 완료하지 못했습니다. 문서 판독 결과와 추가 확인 항목을 확인하세요.")
        if response.get("status") == "failed":
            response["status"] = "partial"
    status = state["response"].get("status")
    _emit(state, "final", "completed", "분석을 완료하지 못해 확인이 필요합니다." if status == "failed"
          else "추가 정보가 필요한 항목을 정리했습니다." if status == "needs_input"
          else "분석 결과를 준비했습니다.")
    return {"response": state["response"]}


def _node_status(update: dict[str, Any]) -> str:
    """노드 반환값에서 상태 코드만 고른다. 문장은 보지 않는다."""
    observations = update.get("observations") or []
    if observations and isinstance(observations[-1], dict):
        return str(observations[-1].get("status") or "ok")
    response = update.get("response") or {}
    return str(response.get("status") or "ok")


def _traced(name: str, node: Any) -> Any:
    """노드 실행 시간과 상태만 기록한다. 반환값은 바꾸지 않는다."""
    def wrapped(state: WorkflowState) -> dict[str, Any]:
        started = perf_counter()
        try:
            update = node(state)
        except Exception:
            trace_log.record(state, node=name, status="error",
                             duration_ms=(perf_counter() - started) * 1000)
            raise
        observations = update.get("observations") or []
        observation = observations[-1] if observations and isinstance(observations[-1], dict) else None
        trace_log.record(state, node=name, status=_node_status(update),
                         duration_ms=(perf_counter() - started) * 1000,
                         observation=observation)
        return update
    return wrapped


@lru_cache(maxsize=1)
def build_workflow():
    builder = StateGraph(WorkflowState)
    for name, node in (("prepare", _prepare), ("load_case", _load_case), ("understand", _understand), ("documents", _documents),
                       ("case_understand", _case_understand), ("merge_facts", _merge_case),
                       ("merge_documents", _merge_documents), ("decide", _decide), ("laws", _laws),
                       ("assemble", _assemble), ("calculate", _calculate),
                       ("explain", _explain), ("match", _match), ("contract_review", _contract_review),
                       ("document_comparison", _document_comparison),
                       ("payslip_review_v2", _payslip_review_v2),
                       ("reference", _reference), ("mcp", _mcp), ("answer", _answer),
        ("validate", _validate), ("finish", _finish), ("triage_slots", _clarify_case), ("save_case", _save_case)):
        builder.add_node(name, _traced(name, node))
    builder.add_edge(START, "prepare")
    builder.add_edge("prepare", "load_case")
    builder.add_edge("load_case", "understand")
    builder.add_conditional_edges("understand",
                                  lambda state: "documents" if state.get("question_purpose") else "finish",
                                  {"documents": "documents", "finish": "finish"})
    builder.add_conditional_edges("documents", _route_document_comparison,
                                  {"document_comparison": "document_comparison", "payslip_route": "payslip_route"})
    builder.add_node("payslip_route", lambda state: {})
    builder.add_edge("document_comparison", "finish")
    builder.add_conditional_edges("payslip_route", _route_payslip_review,
                                  {"payslip_review_v2": "payslip_review_v2", "case_understand": "case_understand"})
    builder.add_conditional_edges("payslip_review_v2", lambda state: "finish" if state.get("payslip_v2_ok") else "case_understand",
                                  {"finish": "finish", "case_understand": "case_understand"})
    builder.add_edge("case_understand", "merge_facts")
    builder.add_edge("merge_facts", "merge_documents")
    builder.add_conditional_edges("merge_documents", _route_contract_review,
                                  {"contract_review": "contract_review", "decide": "decide"})
    builder.add_edge("contract_review", "finish")
    builder.add_conditional_edges("decide", _route_decision,
                                  {name: name for name in ("laws", "assemble", "calculate", "explain", "finish")})
    builder.add_edge("laws", "decide")
    builder.add_edge("assemble", "decide")
    builder.add_edge("calculate", "decide")
    builder.add_edge("explain", "match")
    builder.add_edge("match", "reference")
    builder.add_edge("reference", "mcp")
    builder.add_edge("mcp", "answer")
    builder.add_edge("answer", "triage_slots")
    builder.add_edge("triage_slots", "validate")
    builder.add_edge("validate", "finish")
    builder.add_edge("finish", "save_case")
    builder.add_edge("save_case", END)
    return builder.compile()


def run_workflow(payload: dict[str, Any], registered_tools: dict[str, Any] | None = None,
                 explanation_generator: Any = None, progress_callback: Any = None,
                 action_selector: Any = None, trace_sink: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    started = perf_counter()
    state = build_workflow().invoke({"payload": payload, "registered_tools": registered_tools,
                                     "explanation_generator": explanation_generator,
                                     "progress_callback": progress_callback,
                                     "action_selector": action_selector,
                                     "run_id": trace_log.new_run_id(), "trace_sink": trace_sink})
    response = state["response"]
    # 추적 ID는 계약 필드가 아니다. API 모델은 이 키를 무시한다.
    response["run_id"] = state.get("run_id")
    trace_log.record(state, node="run", status=str(response.get("status")),
                     duration_ms=(perf_counter() - started) * 1000)
    return response
