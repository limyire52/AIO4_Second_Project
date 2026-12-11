"""마스킹된 M3 본문을 M1 내부 검색 Context로 변환한다.

짧은 계약서는 문장 검색으로 충분하다. 로컬 ONNX 모델이 설정된 경우에만
긴 문서의 후보 대목을 임베딩으로 재정렬하며 본문을 외부 API에 보내지 않는다.
"""
from __future__ import annotations

import re
from importlib import import_module
from typing import Any

MAX_PASSAGES = 6
MAX_CONTEXT_CHARS = 3000


def _passages(documents: dict[str, Any]) -> list[dict[str, Any]]:
    passages = []
    for file_id, document in documents.items():
        data = document.data if hasattr(document, "data") else document.get("data", {})
        if not data.get("masked"):
            continue
        for page, text in enumerate(data.get("masked_pages") or [], 1):
            if not isinstance(text, str):
                continue
            # PDF의 시각적 줄바꿈을 보존하되 긴 페이지를 작게 나누어 위치를 유지한다.
            lines = [line.strip() for line in text.splitlines() if line.strip()]
            chunk = ""
            for line in lines:
                if len(chunk) + len(line) > 600 and chunk:
                    passages.append({"file_id": file_id, "page": page, "text": chunk})
                    chunk = ""
                chunk = (chunk + "\n" + line).strip()[:600]
            if chunk:
                passages.append({"file_id": file_id, "page": page, "text": chunk})
    return passages


def select_context(question: str, documents: dict[str, Any],
                   focus: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """질문과 맞는 마스킹 구절을 반환한다. 모델 미설정 시 로컬 어휘 검색."""
    passages = _passages(documents)
    if not passages:
        return []
    terms = set(re.findall(r"[가-힣A-Za-z0-9]{2,}", question.lower()))
    terms.update(word[:-1] for word in tuple(terms) if len(word) > 3 and word[-1] in "은는이가을를의와과에")
    scores = [sum(len(term) for term in terms if term in item["text"].lower())
              for item in passages]
    if len(passages) > 8:
        try:
            semantic = import_module("2_data_search.semantic_retrieval")
            encoder = semantic.configured_encoder()
            if encoder is not None:
                query = encoder.encode(["query: " + question])[0]
                vectors = encoder.encode(["passage: " + item["text"] for item in passages])
                scores = [score + max(0.0, float(vector @ query)) * 20
                          for score, vector in zip(scores, vectors)]
        except Exception:
            # 모델이 불완전해도 문서 검색은 어휘 방식으로 계속 진행한다.
            pass
    ranked = sorted(range(len(passages)), key=lambda index: (-scores[index], index))
    # M1 질문 스킬: 코사인 점수는 후보 순위만 정한다. 쟁점이 명시되면
    # 그 표현이 실제 있는 구절을 우선하고 근거 적합성은 뒤에서 따로 확인한다.
    focus = focus or {}
    if focus.get("skill") and not focus.get("full_review"):
        from .question_skills import BY_NAME
        skill = BY_NAME.get(focus["skill"])
        if skill:
            matching = [index for index in ranked if any(
                term in passages[index]["text"] for term in (*skill.issue_terms, *skill.aliases))]
            if matching:
                ranked = matching
    chosen, total = [], 0
    for index in ranked:
        passage = passages[index]
        if total + len(passage["text"]) > MAX_CONTEXT_CHARS:
            continue
        chosen.append(passage)
        total += len(passage["text"])
        if len(chosen) == MAX_PASSAGES:
            break
    return chosen


def legal_search_terms(context: list[dict[str, Any]]) -> list[str]:
    """개인정보가 섞인 문장 대신 M2의 허용된 표준 용어만 조회에 사용한다."""
    from .term_mapping import TERMS
    text = re.sub(r"\s+", "", " ".join(item["text"] for item in context))
    terms = []
    for term in TERMS:
        if any(re.sub(r"\s+", "", alias) in text for alias in term.legal_terms + term.aliases):
            terms.append(term.legal_terms[0])
    topics = import_module("2_data_search.labor_terms").TOPICS
    for topic in topics:
        if any(len(alias) >= 3 and re.sub(r"\s+", "", alias) in text for alias in topic.aliases):
            terms.append(topic.legal)
    return list(dict.fromkeys(terms))[:8]


def whole_document_terms(documents: dict[str, Any]) -> list[str]:
    """전체 분석 요청에서는 모든 쪽의 표준화 가능한 용어를 살핀다."""
    return legal_search_terms(_passages(documents))


def clarification_skipped(user_text: str) -> bool:
    """M1: 모름·기본 기준 요청은 확인된 사실이 아닌 잠정 조건으로 처리한다."""
    return bool(re.search(r"모르겠|모름|기억\s*안|그냥\s*알려|기본\s*기준|기본값|넘어가", user_text or ""))


def clarification_answered(question: str, documents: dict[str, Any], user_text: str,
                           *, recognize_skip: bool = True) -> bool:
    """문서 또는 사용자 답변에 명시된 동일 항목만 중복 질문에서 제외한다."""
    if recognize_skip and clarification_skipped(user_text):
        return True
    patterns = (
        (("연장", "야근"), ("시간", "몇"), {"overtime_hours"}),
        (("근로시간", "근무시간", "소정근로"), (), {"work_hours", "weekly_scheduled_hours"}),
        (("급여", "임금", "월급", "기본급"), ("얼마", "금액"), {"monthly_salary", "hourly_wage"}),
        (("상시", "근로자", "직원", "인원"), ("몇", "규모"), {"employee_count"}),
    )
    fields = set()
    for document in documents.values():
        data = document.data if hasattr(document, "data") else document.get("data", {})
        fields.update(fact.get("field") for fact in data.get("facts", [])
                      if isinstance(fact, dict) and not fact.get("needs_review"))
    from .narrative_facts import extract_narrative_facts
    fields.update(fact["field"] for fact in extract_narrative_facts(user_text))
    for terms, qualifiers, expected in patterns:
        if any(term in question for term in terms) and (not qualifiers or any(q in question for q in qualifiers)):
            return bool(fields & expected)
    return False
