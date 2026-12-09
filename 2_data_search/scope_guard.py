"""지원 법령(근로기준법 등) 범위를 벗어난 질문을 구분한다.

프로그램은 근로기준법과 그 시행령, 최저임금법, 근로자퇴직급여 보장법,
산업재해보상보험법을 다룬다. 명시 조문·쟁점·현장 표현이 하나도 없고 다른
법 영역을 가리키는 표현만 있을 때 범위 밖으로 판단한다.
"""
from __future__ import annotations

from .labor_terms import LABOR_LAWS, compact

SUPPORTED_LAWS = LABOR_LAWS

# 지원 법령과 무관한 영역을 가리키는 표현. 근로 신호가 없을 때만 사용한다.
# 모욕·명예훼손·고소·합의금처럼 노동 사건에서도 쓰이는 말은 넣지 않는다(직장 내 괴롭힘 오탐).
OTHER_DOMAIN_TERMS = (
    "민법", "형법", "상법", "민사소송", "가사소송", "행정소송",
    "임대차",  # 주택·상가 임대차 보증금처럼 근로와 무관한 영역
    "이혼", "상속", "유언", "양육비", "친권", "재산분할",
    "교통사고", "음주운전",
)

_SCOPE_NAMES = ("근로기준법, 최저임금법, 기간제 및 단시간근로자 보호 등에 관한 법률, "
                "근로자퇴직급여 보장법, 산업재해보상보험법")
_CITATION_MESSAGE = f"지원 법령 범위 밖의 조문은 안내하지 않습니다. {_SCOPE_NAMES}과 그 시행령만 다룹니다."
_QUESTION_MESSAGE = f"이 질문은 지원 법령 범위({_SCOPE_NAMES})를 벗어나 해당 없음으로 안내합니다."


def excluded(question, supported, unsupported, topics, matches) -> dict | None:
    """범위 밖이면 안내 정보를, 근로 관련 신호가 있으면 None을 돌려준다."""
    if supported or topics or matches:
        return None
    if unsupported:
        detected = [f"{item['law']} {item['article']}" for item in unsupported]
        return {"reason": "citation", "detected": detected,
                "message": _CITATION_MESSAGE, "supported_laws": list(SUPPORTED_LAWS)}
    text = compact(question)
    detected = [term for term in OTHER_DOMAIN_TERMS if compact(term) in text]
    if not detected:
        return None
    return {"reason": "question", "detected": detected,
            "message": _QUESTION_MESSAGE, "supported_laws": list(SUPPORTED_LAWS)}
