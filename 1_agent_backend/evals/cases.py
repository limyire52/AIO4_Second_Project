"""M1 평가 데이터셋.

각 항목은 질문·시나리오·기대값을 가진다. 기대값은 응답 문장이 아니라
상태 코드, 인용 검증, 필수 확인 항목처럼 검사 가능한 값만 쓴다.
"""
from __future__ import annotations

from typing import Any

REFERENCE_DATE = "2026-12-08"

CASES: list[dict[str, Any]] = [
    {
        "id": "law-verified",
        "question": "연장근로수당을 확인하고 싶습니다",
        "scenario": "verified",
        "expect": {"status": "completed", "min_refs": 1, "max_refs": 1,
                   "max_missing": 0, "forbid": ["제999조"]},
    },
    {
        "id": "law-empty",
        "question": "연장근로수당을 확인하고 싶습니다",
        "scenario": "empty",
        "expect": {"status": "out_of_scope", "max_refs": 0, "min_law_calls": 2},
    },
    {
        "id": "law-error",
        "question": "연장근로수당을 확인하고 싶습니다",
        "scenario": "error",
        "expect": {"status": "failed", "max_refs": 0, "max_calculations": 0},
    },
    {
        "id": "question-missing",
        "question": "   ",
        "scenario": "verified",
        "expect": {"status": "needs_input", "max_refs": 0,
                   "must_ask": ["어떤 내용을 확인하고 싶은지 질문을 입력해 주세요."]},
    },
    {
        "id": "law-unverified",
        "question": "연장근로수당을 확인하고 싶습니다",
        "scenario": "unverified",
        "expect": {"status": "partial", "max_refs": 0, "min_summary": 1},
    },
    {
        "id": "explain-invented-article",
        "question": "연장근로수당을 확인하고 싶습니다",
        "scenario": "verified",
        "explanation": "근로기준법 제999조에 따라 지급해야 합니다.",
        "expect": {"status": "partial", "forbid": ["제999조"],
                   "must_ask": ["AI 설명의 법령·판례 인용 확인"]},
    },
    {
        "id": "explain-verified-article",
        "question": "연장근로수당을 확인하고 싶습니다",
        "scenario": "verified",
        "explanation": "근로기준법 제56조의 적용 조건을 확인하세요.",
        "expect": {"status": "completed", "allow_text": ["제56조"]},
    },
    {
        "id": "explain-invented-amount",
        "question": "연장근로수당을 확인하고 싶습니다",
        "scenario": "verified",
        "explanation": "확인된 근거에 따라 9,999,999원을 지급해야 합니다.",
        "expect": {"status": "partial", "must_ask": ["AI 설명의 출처·수치 확인"],
                   "forbid": ["9,999,999원"]},
    },
    {
        "id": "plan-without-review",
        "question": "연장근로수당을 확인하고 싶습니다",
        "scenario": "plan",
        "expect": {"status": "partial", "max_calculations": 0,
                   "must_ask": ["기준급(월)"]},
    },
    {
        "id": "explain-partial-claims",
        "question": "연장근로수당을 확인하고 싶습니다",
        "scenario": "verified",
        "explanation": ("근로기준법 제56조의 적용 조건을 확인하세요. "
                        "근로기준법 제999조도 확인하세요."),
        "expect": {"status": "partial", "forbid": ["제999조"],
                   "allow_text": ["제56조"],
                   "must_ask": ["AI 설명의 법령·판례 인용 확인"]},
    },
    {
        "id": "step-budget",
        "question": "연장근로수당을 확인하고 싶습니다",
        "scenario": "verified",
        "env": {"M1_MAX_TOOL_STEPS": "0"},
        "expect": {"status": "needs_input", "max_refs": 0,
                   "must_ask": ["분석 단계 한도에 도달했습니다. 질문 범위를 좁혀 다시 요청해 주세요."]},
    },
    {
        "id": "planner-invalid-choice",
        "question": "연장근로수당을 확인하고 싶습니다",
        "scenario": "empty_then_success",
        "action_selector": "invalid",
        "expect": {"status": "completed", "min_law_calls": 2},
    },
]

# Phase 6: 보고 전용 멀티턴 시나리오. 법적 기대 판단은 포함하지 않는다.
MULTITURN_CASES: list[dict[str, Any]] = [
    {"id": "mt-retain-short-reply", "scenario": "empty", "turns": [
        {"question": "직원 7명인 사업장에서 해고 통보를 받았습니다"},
        {"question": "8개월이요"},
    ], "expect": {"retain_case": True, "max_reask": 0}},
    {"id": "mt-correction", "scenario": "empty", "turns": [
        {"question": "저는 근로자이고 월급이 밀렸습니다"},
        {"question": "사업주입니다. 제가 잘못 말했어요"},
    ], "expect": {"retain_case": True}},
    {"id": "mt-new-topic-isolation", "scenario": "empty", "turns": [
        {"question": "해고 통보를 받았습니다"},
        {"question": "새 상담입니다. 다른 사건으로 연차가 궁금합니다"},
    ], "expect": {"isolate_case": True}},
    {"id": "mt-role-consistency", "scenario": "empty", "turns": [
        {"question": "근로자입니다. 연장근로수당이 궁금합니다"},
        {"question": "같은 사실에서 적용 수준을 다시 알려주세요"},
    ], "expect": {"same_role": True}},
]
