"""M1 단일 Agent의 단계별 실행과 근거 검증 흐름."""
from __future__ import annotations

import logging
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
from .document_context import select_context, legal_search_terms, whole_document_terms, clarification_answered
from .weekly_wage_intent import detect as detect_weekly_wage, assess as assess_weekly_wage

# 설계 참고 (코드 복사 없음):
# https://github.com/langchain-ai/retrieval-agent-template/blob/main/src/retrieval_graph/graph.py (MIT)
# https://github.com/langchain-ai/langgraph (MIT, StateGraph 조건부 분기)
# 현재 M1의 파일 접근·승인·계산 정책은 그대로 적용한다.
logger = logging.getLogger(__name__)
timing_logger = logging.getLogger("uvicorn.error")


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
    question = str(state["payload"].get("question") or "").strip()
    if not question:
        state["response"]["missing_inputs"].append("어떤 내용을 확인하고 싶은지 질문을 입력해 주세요.")
        state["response"]["status"] = "needs_input"
        return {"question_purpose": "", "valid_issues": False, "last_action": "understand",
                "response": state["response"]}
    # 현장어 스킬은 M2와 같은 로컬 사전을 사용하며, 일치한 표현이 있을 때만 선택한다.
    skill_context = {}
    skill_tool = state.get("tools", {}).get("retrieve_workplace_skill")
    if skill_tool is not None:
        try:
            found = skill_tool(question, state["payload"].get("reference_date", ""))
            if found.get("status") == "success" and isinstance(found.get("data"), dict):
                skill_context = found["data"]
        except (TypeError, ValueError, OSError) as exc:
            logger.warning("현장 용어 자료 조회 실패: type=%s", type(exc).__name__)
    observations = [*state.get("observations", [])]
    if skill_context.get("matches"):
        observations.append({"tool": "retrieve_workplace_skill", "status": "success"})
    request_intent = detect_weekly_wage(question, state["payload"].get("additional_note"))
    return {"question_purpose": question, "request_intent": request_intent,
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
        context = select_context(state.get("question_purpose", ""), documents)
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
    selector = state.get("action_selector")
    if selector is not None:
        proposed = selector(options, status, has_plan, reviewed, attempts)
        action = proposed if proposed in options else fallback
        reason = "retry" if action == "laws" and attempts else "calculate" if action == "calculate" else "lookup" if action == "laws" else "enough"
    elif state.get("registered_tools") is None:
        decision = choose_action(options, law_status=status, has_plan=has_plan,
                                 reviewed=reviewed, retry_count=attempts, fallback=fallback)
        action, reason = decision.action, decision.reason_code
    else:
        action = fallback
        reason = "retry" if action == "laws" and attempts else "calculate" if action == "calculate" else "lookup" if action == "laws" else "enough"
    labels = {"laws": "관련 법령 Tool을 선택했습니다.", "assemble": "조회 결과를 확인했습니다.",
              "calculate": "계산 가능 조건 확인 Tool을 선택했습니다.",
              "explain": "확인된 근거로 설명을 정리합니다.", "finish": "추가 확인 필요 여부를 판단했습니다."}
    _emit(state, "decision", "completed", labels[action])
    decisions = [*state.get("decisions", []), {"action": action, "reason_code": reason}]
    return {"next_action": action, "response": state["response"], "decisions": decisions}


def _route_decision(state: WorkflowState) -> str:
    return state["next_action"]


def _laws(state: WorkflowState) -> dict[str, Any]:
    from . import graph as existing

    payload, response = state["payload"], state["response"]
    question = payload.get("question", "")
    note = payload.get("additional_note")
    source_text = f"{question}\n추가 참고사항: {note}" if note else question
    response["highlight_text"] = source_text
    response["narrative_facts"] = extract_narrative_facts(source_text)
    topics = []
    for document in state["documents"].values():
        kind = document.data.get("kind")
        if kind == "contract":
            topics.append("근로계약")
        elif kind == "payslip":
            topics.append("급여명세서")
        fields = {fact.get("field") for fact in document.data.get("facts", []) if isinstance(fact, dict)}
        if "work_hours" in fields:
            topics.append("근로시간")
        if fields.intersection({"overtime_pay", "night_pay", "holiday_pay"}):
            topics.append("연장수당")
    topics = list(dict.fromkeys(topics))[:3]
    search_issue = source_text + ("\n문서 확인 쟁점: " + " ".join(topics) if topics else "")
    # 법제처 API로 검색어가 전달될 수 있어 문서 원문 대신 허용된 법령 용어만 사용한다.
    context = state.get("document_context") or []
    full_review = any(word in question for word in ("전체", "모든", "전반", "조항별"))
    document_terms = (whole_document_terms(state["documents"]) if full_review
                      else legal_search_terms(context))
    if document_terms:
        search_issue += "\n계약서 확인 용어: " + " ".join(document_terms)
    # 스킬에서 실제로 일치한 현장 표현의 법률 검색어만 추가한다.
    skill_terms = [term for match in state.get("skill_context", {}).get("matches", [])
                   for term in match.get("search_terms", []) if isinstance(term, str)]
    if skill_terms:
        search_issue += "\n현장 용어 대응 검색어: " + " ".join(dict.fromkeys(skill_terms))[:200]
    attempts = state.get("law_attempts", 0) + 1
    if attempts > 1:
        search_issue += "\n관련 법령 재확인: " + " ".join(topics or payload.get("categories") or ["근로기준법"])
    _emit(state, "laws", "running", "관련 법령·판례를 조회하고 있습니다." if attempts == 1 else "조회 결과가 부족해 법령을 다시 확인하고 있습니다.")
    started = perf_counter()
    try:
        law = existing._valid_result(state["tools"]["search_law_articles"](
            issue=search_issue, reference_date=payload.get("reference_date", ""),
            categories=payload.get("categories", []), include_cases=True))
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
    for issue in issues:
        if not isinstance(issue, dict) or not isinstance(issue.get("issue_id"), int) or not issue.get("label"):
            return {"response": response, "valid_issues": False, "last_action": "assemble"}
        safe_issue = {**issue, "law_refs": [ref for ref in issue.get("law_refs", []) if existing._verified(ref)]}
        try:
            safe_issue["concept_ids"] = state["tools"]["map_law_issue"](safe_issue)
        except (KeyError, TypeError, ValueError):
            safe_issue["concept_ids"] = []
        response["issue_links"].append(safe_issue)
        response["summary_items"].append(existing._summary(safe_issue))
        # M1: M2가 반환한 필수 사실 질문을 기존 세션 이어가기 API에 전달한다.
        user_text = state.get("source_text") or state.get("payload", {}).get("question", "")
        for question in safe_issue.get("clarifications", []):
            if (isinstance(question, str) and question.strip()
                    and not clarification_answered(question, state.get("documents") or {}, user_text)):
                response["missing_inputs"].append(question.strip())
        for case in issue.get("precedents", []):
            if isinstance(case, dict) and all(isinstance(case.get(k), str) and case[k]
                                              for k in ("case_no", "summary", "url")):
                if case not in response["precedents"]:
                    response["precedents"].append(case)
    if not response["summary_items"] and law.sources:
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
        response["status"] = "partial" if response["missing_inputs"] else "completed"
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
                        state["payload"].get("reference_date", ""))
        status = result.get("status", "error")
    except (KeyError, TypeError, ValueError, OSError) as exc:
        logger.warning("MCP 보충 조회 실패: type=%s", type(exc).__name__)
        status, result = "error", {}
    return {"mcp_lookup": result.get("data", {}) if status == "success" else {},
            "last_action": "mcp", "observations": [*state.get("observations", []),
                                                 {"tool": "lookup_law_with_mcp", "status": status}]}


def _answer(state: WorkflowState) -> dict[str, Any]:
    """M1: 확인된 법령과 문서 사실만으로 질문에 직접 답하고 참고 자료를 구분한다."""
    response = state["response"]
    parts = []
    for item in response.get("summary_items", []):
        refs = [f"{ref['law']} {ref['article']}" for ref in item.get("law_refs", [])
                if ref.get("verified") == "verified" and ref.get("law") and ref.get("article")]
        if not refs:
            continue
        matching = next((issue for issue in response.get("matched_issues", [])
                         if issue.get("issue_id") == item.get("topic_id")), {})
        evidence = matching.get("document_evidence", [])
        locations = [f"업로드 문서 {fact['file_id']} {fact['page']}쪽"
                     for fact in evidence if fact.get("file_id") and isinstance(fact.get("page"), int)]
        location_note = f"; 확인한 문서 위치: {', '.join(dict.fromkeys(locations[:3]))}" if locations else ""
        parts.append(f"{item['title']}: {item['description']} (법령 근거: {', '.join(dict.fromkeys(refs))}{location_note})")
    if not parts:
        response["answer"] = _document_read_note(response) + "질문에 답할 법령 근거를 확인하지 못했습니다. 추가 사실이나 조회 조건을 확인해 주세요."
    else:
        response["answer"] = "질문하신 내용에 대해 확인된 근거는 다음과 같습니다. " + " ".join(parts)
        if state.get("mcp_lookup", {}).get("provider") == "korean-law-mcp":
            response["answer"] += " Korean Law MCP에서 해당 조문 원문도 보충 조회했습니다."
        if response.get("missing_inputs"):
            response["answer"] += " 추가 확인이 필요한 사항: " + " ".join(response["missing_inputs"])
        if response.get("reference_guidance"):
            locations = ", ".join(f"{item['title']} PDF {item['page']}쪽" for item in response["reference_guidance"])
            excerpt = response["reference_guidance"][0]["excerpt"][:180].strip()
            response["answer"] += (f" 보충 설명을 위해 {locations}의 질의회시를 참고했습니다. "
                                   f"자료의 관련 대목: {excerpt}… "
                                   "해당 회시의 사실관계와 질문 상황이 같은지는 원문에서 확인해 주세요.")
    return {"response": response, "last_action": "answer"}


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


@lru_cache(maxsize=1)
def build_workflow():
    builder = StateGraph(WorkflowState)
    for name, node in (("prepare", _prepare), ("understand", _understand), ("documents", _documents), ("decide", _decide), ("laws", _laws),
                       ("assemble", _assemble), ("calculate", _calculate),
                       ("explain", _explain), ("match", _match),
                       ("reference", _reference), ("mcp", _mcp), ("answer", _answer),
                       ("validate", _validate), ("finish", _finish)):
        builder.add_node(name, node)
    builder.add_edge(START, "prepare")
    builder.add_edge("prepare", "understand")
    builder.add_conditional_edges("understand",
                                  lambda state: "documents" if state.get("question_purpose") else "finish",
                                  {"documents": "documents", "finish": "finish"})
    builder.add_edge("documents", "decide")
    builder.add_conditional_edges("decide", _route_decision,
                                  {name: name for name in ("laws", "assemble", "calculate", "explain", "finish")})
    builder.add_edge("laws", "decide")
    builder.add_edge("assemble", "decide")
    builder.add_edge("calculate", "decide")
    builder.add_edge("explain", "match")
    builder.add_edge("match", "reference")
    builder.add_edge("reference", "mcp")
    builder.add_edge("mcp", "answer")
    builder.add_edge("answer", "validate")
    builder.add_edge("validate", "finish")
    builder.add_edge("finish", END)
    return builder.compile()


def run_workflow(payload: dict[str, Any], registered_tools: dict[str, Any] | None = None,
                 explanation_generator: Any = None, progress_callback: Any = None,
                 action_selector: Any = None) -> dict[str, Any]:
    state = build_workflow().invoke({"payload": payload, "registered_tools": registered_tools,
                                     "explanation_generator": explanation_generator,
                                     "progress_callback": progress_callback,
                                     "action_selector": action_selector})
    return state["response"]
