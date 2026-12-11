"""M1 근무표 대화에서 이전 미확인 조건에 대한 짧은 답변을 해석한다."""
from __future__ import annotations

import re


_EXCLUDE = re.compile(r"제외|빼|빼줘|넣지\s*마|포함(?:은|하지)?\s*안|없어|없음|안\s*넣")
_INCLUDE = re.compile(r"포함|넣어|넣어줘|추가|계산해|반영")
_BOTH = re.compile(r"둘\s*다|둘\s*모두|모두|전부|다\s*같이|주휴.{0,12}(?:유급휴일|공휴일)")
_DIRECT_EXCLUDE = re.compile(r"제외|빼|넣지마|포함안|안넣")
_HOURS = re.compile(r"\d+(?:\.\d+)?\s*시간")
_SHORT_HOURS = re.compile(r"^(?:약\s*)?(\d+(?:\.\d+)?)\s*(?:시간|h)?$", re.I)


def vague_include(answer: str) -> bool:
    """포함 의사만 있고 대상·시간을 지정하지 않은 짧은 답변인지 확인한다."""
    compact = re.sub(r"\s+", "", answer)
    return bool((_INCLUDE.search(compact) or compact in {"네", "예", "응", "그래", "맞아요"})
                and not _EXCLUDE.search(compact) and not _HOURS.search(answer)
                and not re.search(r"주휴|유급휴일|공휴일", compact))


def interpret_paid_answer(answer: str, pending: list[str], *, previous_paid: bool = False,
                          stage: str | None = None) -> tuple[str, bool]:
    """한 가지 주휴·유급휴일 질문에만 축약 답변을 적용한다.

    포함 의사만으로 유급시간을 만들어내지 않는다. 다른 미확인 질문이 함께
    있으면 '둘 다'의 지시 대상이 모호하므로 원문을 그대로 계산 Tool에 보낸다.
    """
    short_hours = _SHORT_HOURS.fullmatch(answer.strip())
    if pending != ["paid"] and not (not pending and previous_paid):
        # 여러 미확인 조건이 있으면 축약 표현을 임의의 항목에 붙이지 않는다.
        # 다만 직전 단계에서 숫자만 요청한 경우에만 해당 시간을 이어받는다.
        if not ("paid" in pending and stage in {"weekly_hours", "other_hours"} and short_hours):
            return answer, False
    compact = re.sub(r"\s+", "", answer)
    if short_hours and stage in {"weekly_hours", "other_hours"}:
        value = short_hours[1]
        return (f"주휴는 각 주 {value}시간씩" if stage == "weekly_hours" else
                f"유급휴일은 총 {value}시간"), False
    if _HOURS.search(answer):
        return answer, False
    named_one = bool(re.search(r"주휴|유급휴일|공휴일", compact))
    if _EXCLUDE.search(compact) and (_BOTH.search(compact) or
                                     not named_one and _DIRECT_EXCLUDE.search(compact)):
        return "주휴·유급휴일은 제외", False
    if (compact in {"네", "예", "응", "그래", "맞아요", "그렇게해줘"} or
            _INCLUDE.search(compact) and (not _EXCLUDE.search(compact))):
        return answer, True
    return answer, False


def paid_clarification(weekly_scope: bool, other_scope: bool, *, repeated: bool = False,
                       target: str | None = None) -> str:
    """이미 확인한 범위는 다시 묻지 않고 부족한 유급시간만 요청한다."""
    if weekly_scope:
        return "주휴수당 조건은 받았습니다. 유급휴일 자체 임금은 총 몇 시간 포함할까요? 숫자만 답하거나 해당하지 않으면 제외라고 해주세요."
    if other_scope:
        return "유급휴일 조건은 받았습니다. 주휴수당은 각 주 몇 시간 포함할까요? 숫자만 답하거나 해당하지 않으면 제외라고 해주세요."
    if target == "other_hours":
        return "유급휴일 자체 임금을 포함할 총 시간이 몇 시간인가요? 숫자만 답해도 됩니다."
    if repeated:
        return "포함할 수 있습니다. 먼저 주휴수당의 1주 유급시간을 숫자로 알려주세요. 시간을 모르면 '모름'이라고 답해 주세요."
    return "주휴수당과 유급휴일 임금을 포함할게요. 먼저 주휴수당은 각 주 몇 시간으로 계산할까요? 숫자만 답해도 됩니다."
