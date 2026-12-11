"""M2·M3 내부 필드와 추가 확인 항목을 사용자용 표현으로 변환한다."""
from __future__ import annotations

FIELD_LABELS = {
    "monthly_salary": "월급", "base_salary": "기본급", "hourly_wage": "시급",
    "bonus": "상여금", "overtime_pay": "연장근로수당", "night_pay": "야간근로수당",
    "holiday_pay": "휴일근로수당", "gross_pay": "공제 전 지급총액",
    "deductions": "공제총액", "net_pay": "실지급액", "work_hours": "근로시간 기재",
    "break_time": "휴게시간 기재", "break_minutes": "휴게시간(분)",
    "payment_period": "급여 귀속기간", "pay_period": "급여 귀속기간",
    "payment_date": "급여 지급일", "contract_period": "계약기간",
    "weekly_scheduled_hours": "주 소정근로시간", "employee_count": "상시근로자 수",
    "overtime_hours": "연장근로시간", "daily_ordinary_wage": "1일 통상임금",
    "hourly_ordinary_wage": "통상시급", "total_deduction": "공제총액",
    "issue_date": "발행일", "hire_date": "입사일", "retirement_date": "퇴직일",
    "retire_date": "퇴사일", "dismissal_date": "해고일", "leave_start": "휴가 시작일",
    "leave_end": "휴가 종료일", "shutdown_start": "휴업 시작일",
    "shutdown_end": "휴업 종료일", "raw_total": "수당 합계",
    "total_expense": "출장여비 총액", "corp_card_deduction": "법인카드 차감액",
    "check_in": "출근시각", "check_out": "퇴근시각", "breaks": "휴게시간",
    "date": "근무일", "working_days": "근무일", "holidays": "휴일",
    "wage_components": "임금 구성항목", "calculation_method": "임금 계산방법",
}


def field_label(value: str) -> str:
    return FIELD_LABELS.get(value, "문서에서 확인한 항목")


def followup_questions(missing_inputs: list[str]) -> list[str]:
    """내부 상태 코드를 화면에서 읽을 수 있는 짧은 요청으로 바꾼다."""
    replacements = {
        "document_review_confirmed": "첨부 문서의 원문과 추출 내용을 확인해 주세요.",
        "privacy_review_confirmed": "개인정보 마스킹 상태를 확인해 주세요.",
        "ordinary_wage_confirmed": "통상임금에 포함되는 항목을 확인해 주세요.",
        "applicability_confirmed": "해당 법령이 적용되는 사업장 조건을 확인해 주세요.",
        "LAW_API_OC": "법령 조회 설정을 확인해 주세요.",
    }
    output = []
    for item in missing_inputs:
        text = replacements.get(item, item)
        if isinstance(text, str) and text.strip() and text not in output:
            output.append(text)
    return output
