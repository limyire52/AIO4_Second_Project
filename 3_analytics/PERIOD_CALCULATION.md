# M1 담당자용: 날짜 범위를 지정한 근무표 계산

3번 폴더의 `roster_payroll.calculate_roster` 및 `roster_conversation.calculate`에
기간 입력을 추가했습니다. 1번 폴더·API·프론트엔드·Tool 등록은 변경하지 않았습니다.

## 호출

```python
from importlib import import_module

calculator = import_module('3_analytics.roster_payroll')
result = calculator.calculate_roster(
    authorized_path,  # M1에서 파일 토큰/보관기간을 검증한 경로
    '',
    {
        'worker_name': selected_name,  # 서버 내부 선택에만 사용
        'start_date': '2026-12-14',
        'end_date': '2026-12-20',
        'hourly_wage': '12000',        # 예시값. 실제 문서/확인값 사용
        'inputs_confirmed': True,
        'premium_applies': True,      # 실제 확인한 적용 조건
        'holidays_confirmed': True,
        'holiday_dates': confirmed_holiday_dates,
        'overnight_confirmed': confirmed_overnight_rule,
        'paid_hours_confirmed': True,
        'weekly_paid_hours': {},
        'other_paid_hours': '0',
    },
)
```

기존 대화 함수로 연결하면 `roster_conversation.calculate(path, question, token,
previous=state, manual={...})`의 `manual`에 같은 필드를 넣습니다.
명시적으로 전달한 날짜는 세션 옵션에 보관됩니다. 대상 변경·새 요청에서는 M1이
원하는 기간을 다시 명시해야 합니다. M3가 질문에서 ‘1주차’, ‘그중’, ‘이번 달’을 해석하지 않습니다.
M1이 문서의 날짜/제목과 사용자 질문을 대조해 시작일·종료일을 확정해 주세요.

대화 함수는 이제 **연도까지 명시한 날짜 표현**도 제한적으로 처리합니다.
`2026-12-14 하루만`, `2026년 12월 14일만`,
`2026-12-14부터 2026-12-20까지`, `계산 기간: 2026-12-14 ~ 2026-12-20`을 지원합니다.
질문 또는 최신 추가 답변의 기간을 반영하며 다음 답변에서도 유지합니다.
실제 휴일 날짜 목록은 계산 기간으로 해석하지 않습니다.
잘못된 날짜·역순·한쪽만 있는 범위·날짜 부정/대안 표현은 확인 요청으로 남겨
기존 전체 기간 총액을 반환하지 않습니다. 확정된 새 기간 답변으로 해제합니다.
기간이 바뀌면 기존 `paid_period_confirmed`를 해제하므로 유급시간은 해당 기간의 값인지 다시 확인해야 합니다.
상대 날짜·문서상의 주차 해석은 여전히 M1 책임이며 공통 계산 도구는 명시적 날짜 인자만 받습니다.

대화 숫자 정정은 `시급 12000원이 아니라 시급 15000원`, `시급 12000원 말고 15000원`,
`주휴는 8시간이 아니라 4시간`, `유급휴일은 8시간 말고 4시간`처럼
단위를 명시한 표현을 지원합니다. 부정한 첫 숫자는 사용하지 않습니다.
부정만 있고 대체값이 없거나 복수 값이 남으면 총액을 보류하고 새 확정값을 묻습니다.
관련 없는 다음 답변으로 확인 상태가 자동 해제되지 않습니다. 이 규칙은 일반 자연어 이해를 대체하지 않습니다.

## 날짜 및 집계 규칙

- `start_date`, `end_date`: 둘 다 생략하면 기존 전체 기간 계산입니다.
- 하나만 전달·잘못된 날짜·역순·해당 기록 없음: `missing_input`, 총액 없음.
  문자열은 정확한 `YYYY-MM-DD`여야 합니다. 지원하지 않는 타입/길이는 설정 오류입니다.
- 양 끝 날짜를 모두 포함하며 **출근일** 기준으로 근무 한 건을 선택합니다.
  자정을 넘는 근무를 달력 자정에서 쪼개지 않습니다.
- `data.records`, `data.work_records.records`에는 선택 기간의 기록만 넣습니다.
  날짜를 못 읽은 미완성 기록은 기간 밖이라고 확정할 수 없어 확인 대상으로 남을 수 있습니다.
- 주간 연장시간 판단에는 업로드된 같은 주의 앞선 기록을 사용하고, 금액과 분 수에는
  선택 기간만 합산합니다. 주간 연장 계산을 위해 **원본 기록을 먼저 잘라서 넘기지 마세요.**
- 누락·중복·읽지 못한 기록 검사는 원본 전체를 대상으로 보수적으로 유지합니다.
  기간 밖으로 보이는 자료라도 오류가 있으면 계산을 보류할 수 있습니다.
  업로드에 해당 주의 앞선 기록 자체가 없으면 M3가 복원할 수 없으므로 M1에서 자료를 확인해야 합니다.

## 주휴·기타 유급시간

기간 지정 시 양수의 주휴/기타 유급시간을 넣으려면 `paid_period_confirmed=True`가 추가로 필요합니다.
이는 해당 시간이 **이번 요청 기간에 포함할 값**임을 확인했다는 의미입니다.
주휴는 선택 기록이 있는 주(월요일 날짜 키)만 합산하고, 다른 주 키는 제외합니다.
부분 주의 주휴시간은 자동 비례 계산하지 않습니다.
`other_paid_hours`는 날짜 없는 합계이므로 M1이 지정 기간의 값으로 다시 확인해야 합니다.
0시간/빈 주휴 맵은 계산 범위에서 제외하는 것이며 지급 의무가 없다는 판단은 아닙니다.

## 반환 확인

공통 Tool 응답은 기존 `status/data/sources/missing_inputs/error`를 유지합니다.
성공할 때만 `data.expected_amount`를 사용하세요.
기간 지정 시 `data.period`에는 아래 항목이 추가됩니다.

```text
start_date / end_date
inclusive = true
basis = shift_start_date
selected_records / excluded_records  # 휴무 기록도 포함한 건수
weekly_context = uploaded_records
```

총액은 세전 조건부 예상액이며, `period`는 사용자가 요청한 범위이지 원본 기록의 완전성이나
법률 적용 확인이 끝났다는 표시가 아닙니다.

## 테스트

`tests/test_roster_period.py`: 하루·경계일·각 주·전체, 부분 주의 연장 문맥,
잘못된 날짜·빈 기간, 유급시간 확인, 익일 근무 귀속, 대화 함수 전달을 검증합니다.
