"""M3 수당·임금 계산 Tool 골조 (담당: 임이레)."""
from __future__ import annotations

from typing import Any

SUPPORTED_CALC_TYPES = {"overtime", "minwage", "annual", "injury"}


def calculate_labor(calc_type: str, inputs: dict[str, Any]) -> dict[str, Any]:
    """
    TODO(M3):
    - _job.html 계산 모달 4종 구현: overtime | minwage | annual | injury
    - 필수 입력이 없으면 status="missing_input" + missing_inputs 반환
    - 모든 계산 결과에 rows(항목표), assumptions(가정), law(근거 법조항) 필수 포함
    """
    if calc_type not in SUPPORTED_CALC_TYPES:
        return {
            "status": "error",
            "data": {},
            "sources": [],
            "missing_inputs": [],
            "error": f"지원하지 않는 계산 유형입니다: {calc_type}",
        }

    if calc_type == "overtime":
        base_salary = inputs.get("base_salary")
        overtime_hours = inputs.get("overtime_hours")
        missing = [k for k, v in [("base_salary", base_salary), ("overtime_hours", overtime_hours)] if v is None]
        if missing:
            return {
                "status": "missing_input",
                "data": {},
                "sources": [],
                "missing_inputs": missing,
                "error": None,
            }
        hourly = base_salary / 209
        expected = round(hourly * overtime_hours * 1.5)
        return {
            "status": "success",
            "data": {
                "calc_type": "overtime",
                "badge": f"예상 연장수당 {expected:,}원",
                "law": "근로기준법 제56조 제1항",
                "expected_amount": expected,
                "actual_amount": inputs.get("actual_paid"),
                "rows": [
                    ["월 기본급", f"{base_salary:,}원"],
                    ["연장근로 시간", f"{overtime_hours}시간 (1.5배)"],
                    ["법정 예상 연장수당", f"{expected:,}원"],
                ],
                "assumptions": ["상시 5인 이상 사업장", "월 소정근로시간 209시간 기준"],
            },
            "sources": [],
            "missing_inputs": [],
            "error": None,
        }

    return {
        "status": "empty",
        "data": {"calc_type": calc_type},
        "sources": [],
        "missing_inputs": [],
        "error": None,
    }
