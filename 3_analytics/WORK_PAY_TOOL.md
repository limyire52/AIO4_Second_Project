# M1 연동 안내: 사람·기간·계산 항목 공통 도구

## 제공 범위

진입점은 `3_analytics.work_pay_tool.calculate_work_pay`입니다.
문서를 서버 내부에서 읽고, 명시한 사람·날짜 범위·계산 항목으로 조건부 예상액을 반환합니다.
기존 `roster_payroll`의 계산식과 누락·중복 검사를 사용합니다.
파일 형식은 기존 근무표 리더의 PDF·XLSX·일반 HWP 5·HWPX·PNG/JPG/JPEG 범위입니다.
표 구조·OCR 판독에 따른 제한도 그대로 적용됩니다. 모든 서식을 보장하지 않습니다.

이번 작업은 3번 폴더만 변경했습니다. M1 Tool 등록, API·화면 연결, 자연어/주차 해석은 아직 하지 않았습니다.
이 문서는 M1 담당자가 연결할 때 사용할 약속이며 공통 Pydantic 계약을 수정한 것은 아닙니다.

## 역할 분담

1. M1은 업로드 파일의 소유 토큰·보관 기간을 검증하고 경로를 서버에서 결정합니다.
2. M1은 질문·문서 문맥으로 대상자와 실제 날짜 범위, 계산 항목을 확정합니다.
   ‘1주차’, ‘그 사람’, ‘수당’이 모호하면 추가 질문을 합니다.
3. M3는 확정된 입력으로 원본을 다시 읽고 계산합니다. 문장 해석이나 법률 적용 판단을 하지 않습니다.
4. M1은 반환 `status`와 `missing_inputs`를 확인해 추가 질문 또는 결과 설명을 합니다.
   누락 조건을 임의로 true로 채우지 않습니다.

## 함수 인자

```python
calculate_work_pay(
    file_path, person, start_date, end_date, items, conditions=None,
    *, file_id=None, identity_key=None,
)
```

| 인자 | 형식과 의미 |
|---|---|
| `file_path` | M1에서 접근 권한 확인을 마친 원본 경로. LLM이 임의로 만든 경로를 받지 않음 |
| `person` | `{'name': selected_name}` 또는 `{'worker_id': selected_id}` 중 하나만 |
| `start_date/end_date` | 모두 필수. 정확한 YYYY-MM-DD 문자열, 양 끝 포함 |
| `items` | 아래 항목 ID의 중복 없는 리스트. 최소 한 개 |
| `conditions` | 기존 `roster_payroll.Options`의 조건. 사람·기간은 전용 인자로만 전달 |
| `file_id` | 근거 미리보기 연결용 불투명 업로드 ID. 로컬 경로나 원본 파일명이 아님 |
| `identity_key` | 익명 ID를 생성한 서버 내부 비밀 키. LLM·브라우저·로그에 보내지 않음 |

실명은 서버 내부 선택에만 사용합니다. 익명 ID로 요청하려면
`work_records.parse_work_records(..., identity_key=server_key)`가 반환한 `worker_id`와
같은 `identity_key`를 사용합니다. 이름-ID 매핑은 M1이 로컬에서 관리합니다.
이전 `roster_conversation`의 ID는 별도 형식이므로 그대로 혼용하지 않습니다.
키를 생략하고 실명을 쓰면 호출마다 새로운 익명 ID가 만들어집니다.
동명이인은 이 도구만으로 구분되지 않으므로 문서/시트 분리 등 명시적인 식별이 필요합니다.

## 항목 ID와 금액 범위

| ID | 금액 범위 |
|---|---|
| `total` | 순근무 기본분 + 연장·야간·휴일 가산분 + 확인된 주휴·기타 유급분 |
| `base` | 전체 순근무시간의 시급 1배분 |
| `overtime_premium` | 연장 가산분만. 기본분 제외 |
| `overtime_pay` | 연장시간 기본분 + 연장 가산분. 야간 가산분은 별도 |
| `night_premium` | 야간 가산분만. 기본분 제외 |
| `holiday_premium` | 휴일 가산분만. 기본분 제외 |
| `holiday_pay` | 휴일근무 기본분 + 휴일 가산분. 야간 가산분은 별도 |
| `weekly_paid` | 확인하여 전달한 주휴 유급시간의 금액 |
| `other_paid` | 확인하여 전달한 기타 유급시간의 금액 |

`total`은 단독으로만 요청합니다. 다른 항목끼리는 복수 조회가 가능하지만,
**반환 항목을 합산하지 않습니다.** 예를 들어 `overtime_pay`에 이미
`overtime_premium`이 포함돼 있습니다. 전체 합계는 `total`로 별도 요청하세요.
`amount_basis`로 기본분 포함/가산분 여부를 구분할 수 있습니다.
적용 조건상 가산 미적용이면 가산분은 0이고 `*_pay`에는 해당 기본분만 포함됩니다.
없는 야간 총액·평균임금·퇴직금·세금·공제·차액 계산 등을 이 도구로 추정하지 마세요.
일반 `calc.calculate_labor`와도 금액을 자동 합산하지 않습니다.

## 전달할 조건

- 문서에서 유일하게 읽힌 시급·명시된 조건은 기존 `document_info()`로 가져옵니다.
  `conditions`에 명시한 값이 우선합니다. 불분명한 적용 조건은 M1에서 확인해야 합니다.
- `inputs_confirmed`: 대상·기록·시급 원본 대조 확인.
- `hourly_wage`: 확인된 통상시급 문자열. 예: `'12000'`, `'12,000'`, `'12000.5'`.
- `premium_applies`: 지원하는 일반 근로시간제의 가산 적용 여부. 불명확하면 계산 보류.
- `holidays_confirmed`, `holiday_dates`: 토·일요일을 일괄 휴일로 추정하지 않고 실제 휴일 날짜 확인.
- `overnight_confirmed`: 익일 퇴근·휴게의 날짜 귀속 기준 확인.
- `paid_hours_confirmed`, `weekly_paid_hours`, `other_paid_hours`: 유급시간 범위 확인.
  양수 시간을 포함하면 `paid_period_confirmed=True`도 필요합니다.
- `ocr_confirmed`: 이미지·스캔 PDF는 이 값이 true여야 금액을 반환합니다.
  새 파일/판독 결과에서는 이전 확인을 그대로 재사용하지 마세요.

항목별 계산도 현재는 전체 근무표 계산기와 같은 조건을 요구합니다.
예를 들어 야간 가산분만 요청해도 휴일/유급시간 범위 등 기존 확인 절차를 생략하지 않습니다.
문서 자체가 없는 날이나 변경 시급을 추정하지 않으며, 기간 중 단일 확인 시급을 사용합니다.
서로 다른 시급이 적용되는 기간은 분리해 확인해야 합니다.

## 호출 예시 (서버 내부)

아래 예시의 시급·조건은 테스트 설명용입니다. 서비스에서는 문서/사용자 확인값을 전달하세요.

```python
from importlib import import_module

calculate = import_module('3_analytics.work_pay_tool').calculate_work_pay
result = calculate(
    file_path=authorized_path,
    person={'name': selected_name},
    start_date='2026-12-14',
    end_date='2026-12-20',
    items=['overtime_pay'],
    conditions={
        'hourly_wage': '12000',
        'inputs_confirmed': True,
        'premium_applies': True,
        'holidays_confirmed': True,
        'holiday_dates': confirmed_holidays,
        'overnight_confirmed': confirmed_overnight,
        'paid_hours_confirmed': True,
        'weekly_paid_hours': {},
        'other_paid_hours': '0',
        'ocr_confirmed': confirmed_ocr,
    },
    file_id=uploaded_id,
    identity_key=server_session_secret,
)
if result['status'] == 'success':
    calculations = result['data']['calculations']
else:
    questions = result['missing_inputs']
    # error이면 error의 안전한 안내문을 처리하고 금액을 표시하지 않음
```

익명 ID 선택은 같은 호출의 `person`만 `{'worker_id': selected_worker_id}`로 바꿉니다.
M1 Tool 등록 예: `tools['calculate_work_pay'] = import_module('3_analytics.work_pay_tool').calculate_work_pay`.
등록·래퍼의 `file_path`, `identity_key`는 서버가 주입하고, LLM 입력 스키마에는 노출하지 마세요.
이 예시를 1번 폴더에 이번 작업에서 적용하지 않았습니다.

## 반환값과 기간 규칙

공통 응답 키는 `status/data/sources/missing_inputs/error`입니다.
`sources`는 빈 목록이며 공식 법령 검증 결과를 뜻하지 않습니다.

- `status=success`일 때만 금액 사용. `data.calculations[]`에 항목별 `item`, `label`,
  `amount_basis`, `formula`, `expected_amount`, `exact_amount`, `unit`를 반환합니다.
- 단일 항목에만 `data.expected_amount`를 제공합니다. 복수 항목에는 단일 합계가 없습니다.
- `data.period`: 출근일 기준 선택 기간·포함/제외 건수. 익일 근무를 자정에서 쪼개지 않습니다.
- `data.work_records`: 공통 파싱 결과와 익명 직원 ID, 원문 쪽/블록/셀 및 누락/확인 사유.
- `data.assumptions`, `can_sum_items=False`, `overlap_note`도 설명에 반영하세요.
- 누락·중복·잘못된 기간·OCR 미확인 등으로 보류되면 `calculations=[]`이고 금액이 없습니다.
- Decimal 계산 후 각 조회 금액의 최종 값만 원 단위 HALF_UP 반올림합니다.

주간 연장 판단에 앞선 날짜 기록이 필요하므로 **전체 원본을 전달**하고 날짜만 인자로 제한하세요.
앞선 날짜가 원본에 없으면 도구가 복원할 수 없습니다. 누락 검사는 기간 밖도 보수적으로 유지합니다.
주휴·유급시간 및 부분 주의 처리 세부 규칙은 [기간 계산 안내](PERIOD_CALCULATION.md)를 따릅니다.

## 검증 및 남은 연결

`tests/test_work_pay_tool.py`는 모든 항목의 Decimal 정답, 개인/익명 ID, 기간,
중복 합산 방지, 누락 차단, OCR 확인, 쉼표 시급, 반올림, 한글 파일과 로컬 PDF를 검사합니다.
로컬 PDF가 없는 환경에서는 실자료 PDF 테스트만 skip합니다.

이 테스트는 M3 함수의 검증입니다. M1의 질문 해석 → 도구 선택 → 추가 질문 → 응답 렌더링은
M1 담당자가 등록·연결한 후 별도 통합 검증해야 합니다. 현재 API에 자동 연결됐다는 뜻은 아닙니다.
