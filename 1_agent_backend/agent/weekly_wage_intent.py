"""M1: 특정인의 주차별 총임금 요청을 M3 문서·계산 결과와 대조한다.

근무표 행 해석과 금액 산술은 M3의 책임이다. M1은 없는 행이나 계산 결과를
추론해서 채우지 않고, 어느 단계가 비어 있는지만 사용자에게 설명한다.
"""
from __future__ import annotations

import re
from typing import Any

_TOTAL_WAGE = re.compile(r"총\s*(?:임금|급여)|(?:임금|급여)\s*(?:총액|합계|계산)")
_WEEK = re.compile(r"([1-9]\d*)\s*주차")
_QUOTED_NAME = re.compile(r"['\"‘“]([가-힣]{2,5})['\"’”]")
_POSSESSIVE_NAME = re.compile(r"(?:^|\s)([가-힣]{2,5})(?:의|씨)\b")
_NOT_NAMES = {"근로자", "사용자", "직원", "사람", "본인", "급여", "임금"}


def detect(question: str, additional_note: str | None = None) -> dict[str, Any] | None:
    """명시적인 주차+총임금 질의만 잡아 일반 법령 질문을 가로채지 않는다."""
    if not isinstance(question, str) or not _TOTAL_WAGE.search(question) or "주차" not in question:
        return None
    note = additional_note if isinstance(additional_note, str) else ""
    match = (_QUOTED_NAME.search(question) or _POSSESSIVE_NAME.search(question)
             or _QUOTED_NAME.search(note) or _POSSESSIVE_NAME.search(note)
             or re.search(r"(?:추가\s*답변|대상자|근로자\s*이름)\s*[:：]\s*([가-힣]{2,5})(?=\s|$)", note))
    name = match.group(1) if match and match.group(1) not in _NOT_NAMES else None
    weeks = [int(value) for value in _WEEK.findall(question + " " + note)]
    # '1, 2주차'처럼 마지막 숫자에만 주차를 붙인 표기도 허용한다.
    grouped = re.search(r"((?:\d+\s*[,·및과와~\-]\s*)+\d+)\s*주차", question + " " + note)
    if grouped:
        weeks.extend(int(value) for value in re.findall(r"\d+", grouped.group(1)))
    return {"kind": "weekly_total_wage", "target_name": name,
            "weeks": sorted(set(weeks))}


def assess(intent: dict[str, Any], documents: dict[str, Any], response: dict[str, Any],
           has_file: bool) -> None:
    """M3의 실제 관찰값만으로 상태를 결정한다. 금액을 생성하지 않는다."""
    # M3가 현재 근무표를 unknown으로 분류해도 문서 종류를 다시 묻지 않는다.
    response["missing_inputs"] = [item for item in response["missing_inputs"]
                                  if not item.startswith("문서 종류 확인:")]
    missing = []
    if not intent["target_name"]:
        missing.append("총임금을 계산할 근로자 이름을 알려 주세요.")
    if not intent["weeks"]:
        missing.append("계산할 주차를 알려 주세요. 예: 1주차, 2주차")
    if not has_file:
        missing.append("근무표 파일을 첨부해 주세요.")
    if missing:
        response["missing_inputs"] = list(dict.fromkeys([*response["missing_inputs"], *missing]))
        response["status"] = "needs_input"
        response["answer"] = "주차별 총임금을 확인하려면 " + " ".join(missing)
        return
    if not documents:
        response["status"] = "failed" if any("판독 실패" in item for item in response["missing_inputs"]) else "needs_input"
        response["answer"] = "첨부 근무표의 분석 결과를 확인하지 못했습니다. 파일 접근 또는 판독 상태를 확인해 주세요."
        return

    logs = [doc.data.get("work_log") or {} for doc in documents.values()]
    records = [record for log in logs for record in log.get("records", [])
               if isinstance(record, dict)]
    if not records:
        reason = "근무표의 사람별·날짜별 근무 행이 M3에서 구조화되지 않았습니다."
    elif not any(record.get("person_key") or record.get("person_id") for record in records):
        reason = "근무 기록은 있지만 요청한 근로자의 행을 식별할 수 있는 M3 연결값이 없습니다."
    else:
        reason = "M3에 주차별 총임금 합산 결과를 반환하는 계산 Tool이 아직 연결되지 않았습니다."
    response["status"] = "partial"
    weeks = ", ".join(f"{number}주차" for number in intent["weeks"])
    response["answer"] = (f"첨부 문서에서 일부 사실은 확인했지만 {weeks} 총임금은 계산하지 않았습니다. "
                          + reason + " 문서의 시급만으로 근무시간과 수당을 추정하지 않습니다.")
    response["missing_inputs"] = list(dict.fromkeys([*response["missing_inputs"], reason]))
