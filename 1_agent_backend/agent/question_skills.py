"""M1 운영 Agent의 질문별 판단 절차.

참고자료의 M3 동의어 대응표와 M2 인수인계 절차를 M1의 선택 규칙으로
정리한다. 실제 현장어·법령 데이터는 M2 Tool에서 조회하고 이 목록은
자료를 복제하거나 별칭만으로 법적 성격을 확정하지 않는다.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class QuestionSkill:
    name: str
    label: str
    aliases: tuple[str, ...]
    issue_terms: tuple[str, ...]
    evidence_fields: tuple[str, ...]


# 구체적 쟁점을 먼저 선택하여 '주휴수당'을 일반 '휴일수당'으로 처리하지 않는다.
SKILLS = (
    QuestionSkill("weekly_holiday", "주휴수당", ("주휴수당", "주휴급여", "주휴일"), ("주휴",),
                  ("weekly_scheduled_hours", "hourly_wage")),
    QuestionSkill("minimum_wage", "최저임금", ("최저임금", "최저시급"), ("최저임금", "최저시급"),
                  ("monthly_salary", "hourly_wage", "base_salary")),
    QuestionSkill("overtime", "연장근로수당", ("연장근로수당", "연장수당", "잔업수당", "잔업대", "고정OT", "연장근로"),
                  ("연장", "잔업", "시간외", "고정OT"), ("overtime_pay", "overtime_hours")),
    QuestionSkill("night", "야간근로수당", ("야간수당", "심야수당", "심야대", "야간근로"),
                  ("야간", "심야"), ("night_pay",)),
    QuestionSkill("holiday", "휴일근로수당", ("휴일근로수당", "휴일수당", "특근대", "특근수당", "휴일근로"),
                  ("휴일", "특근"), ("holiday_pay",)),
    QuestionSkill("break_time", "휴게시간", ("휴게시간", "쉬는시간", "점심시간", "중식시간", "새참"),
                  ("휴게", "점심", "중식"), ("break_time", "break_minutes")),
    QuestionSkill("work_hours", "근로시간", ("소정근로시간", "근로시간", "근무시간", "출퇴근시간"),
                  ("근로시간", "근무시간", "소정근로"), ("work_hours", "weekly_scheduled_hours")),
    QuestionSkill("annual_leave", "연차휴가", ("연차수당", "연차휴가", "연차", "반반차"),
                  ("연차", "휴가"), ()),
    QuestionSkill("dismissal", "해고", ("권고사직", "해고예고", "해고", "퇴직"),
                  ("해고", "권고사직", "퇴직"), ()),
    QuestionSkill("injury", "산업재해", ("산재", "휴업급여", "재해", "공상"),
                  ("산재", "재해", "휴업급여"), ()),
    QuestionSkill("wage_statement", "임금명세서", ("임금명세서", "급여명세서", "명세서"),
                  ("임금명세서", "급여명세서", "명세서"), ("gross_pay", "net_pay")),
    QuestionSkill("wage", "임금", ("총임금", "총급여", "통상임금", "기본급", "임금", "급여", "시급"),
                  ("임금", "급여", "시급", "통상임금"),
                  ("gross_pay", "monthly_salary", "hourly_wage", "base_salary")),
    QuestionSkill("contract", "근로계약", ("근로계약서", "근로계약", "계약서"),
                  ("근로계약", "근로조건", "계약서"), ()),
)
BY_NAME = {skill.name: skill for skill in SKILLS}
_PERSON = re.compile(r"['‘\"]([가-힣]{2,5})['’\"]|(?:^|\s)([가-힣]{2,4})(?:은|는|이|가|의)\s*[?？]$|(?:^|\s)([가-힣]{2,4})(?=\s+(?:\d+주차|연장|야간|휴일|주휴|임금|급여|수당|근로))")
_WEEK = re.compile(r"([1-9]\d*)\s*주차")
_MONTH = re.compile(r"(20\d{2})\s*년\s*(1[0-2]|[1-9])\s*월")
_NOT_NAMES = {"근로자", "사용자", "사업장", "계약서", "명세서", "근무표"}


def choose_skill(question: str, previous: dict[str, Any] | None = None) -> dict[str, Any]:
    """질문 주제를 고르고 생략된 후속 질문의 주제·기간을 이어받는다."""
    prior = previous if isinstance(previous, dict) else {}
    full = any(word in question for word in ("전체", "모든", "전반", "조항별"))
    selected = next((skill for skill in SKILLS if any(alias in question for alias in skill.aliases)), None)
    if selected is None and not full:
        selected = BY_NAME.get(prior.get("skill"))
    match = _PERSON.search(question)
    person = next((value for value in match.groups() if value), None) if match else None
    if person in _NOT_NAMES or any(person == alias for skill in SKILLS for alias in skill.aliases):
        person = None
    weeks = sorted({int(value) for value in _WEEK.findall(question)})
    month = _MONTH.search(question)
    period = (", ".join(f"{week}주차" for week in weeks) if weeks else
              f"{month.group(1)}-{int(month.group(2)):02d}" if month else prior.get("period"))
    amount = any(word in question for word in ("얼마", "금액", "계산", "총임금", "총급여"))
    return {"skill": selected.name if selected else None, "topic": selected.label if selected else None,
            "person": person or prior.get("person"), "period": period, "full_review": full,
            "wants_amount": amount, "inherited_topic": bool(selected and not any(
                alias in question for alias in selected.aliases))}


def focused_query(question: str, focus: dict[str, Any]) -> str:
    """후속 질문의 생략된 주제만 법령 검색어로 보충한다."""
    skill = BY_NAME.get(focus.get("skill"))
    return f"{question}\n확인할 법률 주제: {skill.label}" if skill and focus.get("inherited_topic") else question


def select_issues(focus: dict[str, Any], issues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """질문한 쟁점과 연결된 M2 issue_link만 남긴다."""
    skill = BY_NAME.get(focus.get("skill"))
    if not skill or focus.get("full_review") or not issues:
        return issues
    scored = [(sum(len(term) for term in skill.issue_terms if term in str(issue.get("label", ""))), index)
              for index, issue in enumerate(issues)]
    score, index = max(scored, key=lambda row: (row[0], -row[1]))
    return [issues[index]] if score else []


def scope_verified(focus: dict[str, Any], evidence: list[dict[str, Any]]) -> tuple[bool, list[str]]:
    """벡터 점수와 별개로 같은 원문에서 대상자·기간·항목을 검증한다."""
    valid = [item for item in evidence if item.get("file_id") and isinstance(item.get("page"), int)
             and not item.get("needs_review")]
    skill = BY_NAME.get(focus.get("skill"))
    fields = set(skill.evidence_fields) if skill else set()
    texts = [str(item.get("raw_text", "")) for item in valid]
    missing = []
    if fields and not any(item.get("field") in fields for item in valid):
        missing.append("질문한 항목과 문서 원문 근거의 연결")
    person = focus.get("person")
    if person and not any(person in text for text in texts):
        missing.append("요청한 대상자의 기록과 문서 근거의 연결")
    periods = [part.strip().replace(" ", "") for part in str(focus.get("period") or "").split(",") if part.strip()]
    if periods and not all(any(period in text.replace(" ", "") for text in texts) for period in periods):
        missing.append("요청한 기간과 문서 근거의 연결")
    if not missing and (person or periods):
        # 한 파일의 다른 행에 있는 사람·기간·금액을 합쳐 확정하지 않는다.
        # 각 기간별 원문 기록 하나에 사람과 질문 항목이 함께 있어야 한다.
        required_periods = periods or [""]
        file_sets = []
        for period in required_periods:
            file_sets.append({str(item["file_id"]) for item in valid
                              if (not fields or item.get("field") in fields)
                              and (not person or person in str(item.get("raw_text", "")))
                              and period in str(item.get("raw_text", "")).replace(" ", "")})
        if not file_sets or not set.intersection(*file_sets):
            missing.append("같은 문서 기록에서 대상자·기간·항목을 함께 확인할 근거")
    return not missing, missing


def ambiguity_questions(focus: dict[str, Any], documents: list[dict[str, Any]]) -> list[str]:
    """M3의 별칭 후보·중복 경고에 한해서 결론을 바꾸는 사실을 묻는다."""
    skill = focus.get("skill")
    questions = []
    for document in documents:
        facts = document.get("facts") or []
        marked = [str(fact.get("raw_text", "")) for fact in facts
                  if isinstance(fact, dict) and fact.get("needs_review")]
        text = " ".join(marked)
        if skill in {"holiday", "overtime"} and any(term in text for term in ("특근대", "특근수당")):
            questions.append("특근대가 지급된 날짜가 원래 근무일인지 휴일인지, 실제 출퇴근·휴게시간을 확인해 주세요.")
        if skill in {"wage", "overtime", "minimum_wage"} and "본봉" in text:
            questions.append("본봉의 대상 기간과 월 기본급 여부를 확인해 주세요.")
        if skill in {"break_time", "work_hours"} and any(term in text for term in ("점심시간", "중식시간", "새참")):
            questions.append("해당 식사·새참 시간을 자유롭게 사용할 수 있었는지 확인해 주세요.")
        if skill in {"wage", "minimum_wage"} and (document.get("statement_details") or {}).get("repeat_groups"):
            questions.append("같은 상여·보너스 항목이 중복 기재된 것인지 확인해 주세요.")
    return list(dict.fromkeys(questions))
