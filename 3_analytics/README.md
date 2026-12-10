# M3 문서 추출 Tool

## 임금명세서의 지급·공제 표 추출

항목별 결과는 기존 `data.statement_details.line_items`에서 확인합니다.
`category`는 지급·공제, `name`은 원래 항목명(기존 공백 정규화 적용), `amount`는 금액,
`raw_text`는 마스킹된 표 머리글·해당 행 또는 본문 행입니다. 조건·정산·미지급 문구를 함께 보존합니다.
동의어는 `canonical_name` 후보로 연결하고 `needs_review=true`로 표시하며 원래 항목명은 유지합니다.
추가 동의어: 본봉→기본급, 국민연금보험료→국민연금, 건강보험료→건강보험,
장기요양보험료·노인장기요양보험료→장기요양보험, 고용보험료→고용보험, 갑근세→소득세.

- DOCX 및 `|`·탭으로 열이 구분된 네이티브 텍스트 표를 지원합니다.
- 지급항목/지급액·공제항목/공제액의 병렬 표, 구분/항목/금액 표, 알려진 항목명이 가로로 놓인 표를 읽습니다.
- 병렬 표의 열 순서가 달라도 머리글로 대응합니다. 조합비 등 미등록 항목은 지급·공제 분류가 명시된 경우 보존합니다.
- 셀에 `원` 단위가 없으면 대응하는 금액 머리글의 `(원)` 표기가 있어야 읽습니다. 천원·만원 머리글은 자동 환산하지 않습니다.
- 중복 머리글·병합 셀·단위가 불명확한 값은 추측하지 않습니다. OCR은 기존 좌표 연결 경로를 유지합니다.
- 기재된 지급총액·공제합계·실지급액은 `critical_amounts`에 보존하며 항목에 중복 추가하지 않습니다.
- 반복 행은 별도 출현으로 유지하고 확인 필요로 표시합니다. 미적용 금액은 제외하되 미지급 금액은 보존합니다.

`facts`와 공통 응답 5개 키, 공개 함수, 의존성은 그대로입니다. 새 표 연결 결과는 원문 대조가 필요하며
표 구조가 없는 임의 배치나 모든 미등록 항목을 자동 분류하지는 않습니다. 법적 판단은 수행하지 않습니다.

## 일용직 계약서의 조건·임금 표 추출

기존 facts 형식을 유지하면서 계약서의 한글 날짜 구간과 명시적 문자열 조건을 추가로 읽습니다.
예: `2026년 12월 1일부터 2027년 12월 1일까지` → contract_period=`2026-12-01~2027-12-01`.
유효하지 않거나 역전된 날짜는 생성하지 않습니다. 날짜가 제목 다음 문단에 있는 경우도 확인합니다.

| facts.field | 기재 내용 |
| --- | --- |
| contract_period | 정규화된 계약기간과 원문 근거 |
| work_hours / break_time | 기존 근로·휴게 시각 구간 |
| workplace / job_description | 근무장소·업무내용의 마스킹된 원문 값 |
| working_days / holidays | 스케쥴·취업규칙 등의 문자열과 조건을 축약하지 않고 보존 |
| hourly_wage | 기존 본문에 기재된 시급. 주휴 포함 여부는 원문 확인 |
| base_hourly_wage | 동일 DOCX 표 머리글의 기본시급 셀 |
| weekly_holiday_allowance | 기본시급 표의 주휴수당 구성 셀 후보 |
| stated_hourly_total | 같은 표의 계·합계·총시급 셀. 계산으로 생성한 합계가 아님 |
| wage_basis | 명시적 임금 기준 또는 주휴수당 포함 시급 조항 원문 |
| payment_schedule / wage_calculation_basis | 임금 지급 주기·산정 대상 근무기간이 기재된 원문 |
| wage_conditions | 별도 임금 관련 준수 사항 조항의 원문 |

표 머리글과 값은 동일 DOCX 표의 인접 행·동일 열 개수일 때 대응하며, 열 순서가 바뀌어도 라벨로 연결합니다.
2열 세로 표의 기본시급·총시급도 읽습니다. 세로 표의 주휴수당은 같은 표에 기본시급 기준이 있을 때만
시간당 구성액 후보로 연결합니다. 병합 셀·불명확한 단위는 추측하여 연결하지 않습니다.
명시된 합계 시급과 기본시급을 서로 덮어쓰거나 주휴수당의 지급 의무·포함 적법성을 판단하지 않습니다.
추가된 계약 조건 facts는 needs_review=true입니다. DOCX의 page는 기존 논리 블록 번호이며
source_locations의 part/table/row/paragraph로 원문을 확인합니다.
공통 5개 키·공개 함수·CLI·기존 facts는 유지하며 M1/M2·공통 계약·의존성은 수정하지 않습니다.

날짜는 한글·하이픈·슬래시·마침표(`2026.12.01.`) 표기와 바로 다음 줄로 이어지는 종료일을 지원합니다.
작성일 등 다른 라벨이 붙은 날짜를 종료일로 합치지 않으며, 무기계약의 종료일을 임의 생성하지 않습니다.
`09시 30분부터 18시 30분까지`는 시각 구간으로 변환하고, 갱신·수습·시간 변경 등의 조건은
`raw_text`에 보존합니다. 이미 추출된 값의 표기와 개인정보 마스킹은 유지합니다.
이는 모든 계약서 레이아웃을 보장하지 않습니다. 병합 표·판독 불가·불명확한 항목은 원문 대조가 필요합니다.
형식별 재현 테스트: `python -B -m pytest -q -p no:cacheprovider 3_analytics/tests/test_document_formats.py`.

통합 서버는 재시작 후 새로 업로드한 file_id로 검증하세요. 현재 M1 추출 캐시는 파일 내용 해시로
기존 결과를 재사용하므로 같은 파일 ID의 캐시가 남으면 수정 전 결과가 보일 수 있습니다.
캐시 무효화·추출기 버전 관리는 M1 담당 범위이며 이번 M3 작업에서 변경하지 않았습니다.

## 팀 공유용 동의어 대응표

기준일: 2026-12-09. M3는 문서에 기재된 표현을 표준 **추출 후보**에 연결합니다.
동의어 연결만으로 임금 성격·휴게 인정·연장근로·법적 지급 의무를 확정하지 않습니다.
공통 status/data/sources/missing_inputs/error와 기존 공개 함수·CLI는 유지합니다.

### 기본 facts: RULES + ALIASES

| 표준 field | 연결 표현 | 확인 사항 |
| --- | --- | --- |
| monthly_salary | 월급, 월 급여, 월 보수 | 월 보수는 별칭 후보 |
| base_salary | 기본급, 본봉 | 본봉은 별칭 후보 |
| hourly_wage | 시급, 시간당 임금 | 시간당 임금은 별칭 후보. 통상시급 확정 아님 |
| bonus | 상여금, 보너스, 상여, 정기상여금, 명절상여금, 특별상여금 | 신규 field. 별칭은 지급 조건·대상 기간·임금 성격 확인 필요 |
| overtime_pay | 연장수당, 연장근로수당, 잔업수당, 잔업대, 연장근무수당 | 현장어는 연장 작업 대가인지 확인 |
| night_pay | 야간수당, 야간근로수당, 심야수당, 심야대, 야간근무수당 | 실제 야간 작업 대가인지 확인 |
| holiday_pay | 휴일수당, 휴일근로수당, 특근수당, 특근대 | 특근이 연장인지 휴일인지 확정하지 않음 |
| gross_pay | 지급총액, 총지급액, 공제 전 총액 | 공제 전 금액 후보 |
| deductions | 공제합계, 총공제액, 공제총액 | 상세 명세서에서는 total_deduction으로 연결 |
| net_pay | 실지급액, 차인지급액, 결정(차인)지급액 | 실제 입금 여부까지 확인한 값은 아님 |
| work_hours | 소정근로시간, 근로시간, 근무시간, 출퇴근시간 | 시각 구간. 실제 근로시간 합계나 연장시간 아님 |
| break_time | 휴게시간, 새참(시간), 쉬는시간, 점심시간, 중식시간, 식사시간 | 시각 구간이 명시되어야 함. 별칭은 실제 자유로운 휴게인지 확인 |
| break_minutes | 휴게시간, 새참(시간), 쉬는시간, 점심시간, 중식시간, 식사시간 | 숫자+분이 명시되어야 함. 없는 시간을 생성하지 않음 |
| payment_period | 귀속월, 급여기간 | 상세 날짜에서는 pay_period로 연결 |
| contract_period | 계약기간 | 현재 사실 추출은 명시적인 날짜 구간 중심 |

RULES는 표준 라벨·값 형식·단위, ALIASES는 현장어·동의어 후보를 정의합니다.
별칭 facts는 needs_review=true이고 data.warnings에 원문 확인 안내를 남깁니다.
미적용·과거 금액은 기존 문맥 제외 규칙을 유지하며 미지급 금액을 일괄 제외하지 않습니다.
새 정규식은 모든 띄어쓰기·변형을 무제한으로 지원하지 않습니다. 표의 행·열 근거도 함께 필요합니다.

### 지급 항목 이름: ITEM_NAMES + ITEM_ALIASES

| 원문 항목명(name) | 추가 표준 후보(canonical_name) | 처리 |
| --- | --- | --- |
| 보너스, 상여 | 상여금 | 원문 이름 보존, alias_requires_confirmation |
| 정기상여금, 명절상여금, 특별상여금 | 상여금 | 지급 조건·기간은 원문 확인 |
| 상여금 | 원래 이름 유지 | 명시된 상여금 항목으로 추출. 법적 성격은 판단하지 않음 |

canonical_name은 같은 표현군을 비교하기 위한 이름이며 원문 name을 덮어쓰지 않습니다.
OCR과 텍스트/DOCX에서 같은 대응표를 사용하고, API 후보도 검증·마스킹 후 같은 기준으로 표시합니다.
상여금과 보너스처럼 이름만 다른 동일 금액 후보가 반복되면 repeat_groups에 묶고 자동 합산하지 않습니다.
성과급·격려금·포상금은 이번에 상여금 동의어로 자동 통합하지 않았습니다.
ITEM_NAMES의 지급 분류는 기재 항목의 분류이며 통상임금·최저임금 산입 여부를 의미하지 않습니다.

### 상세 명세서 금액: STATEMENT_LABELS

| 상세 field | 연결 표현 |
| --- | --- |
| gross_pay / total_deduction / net_pay | 지급총액·총지급액 / 공제총액·총공제액·공제합계 / 실지급액·차인지급액·결정(차인)지급액 |
| daily_ordinary_wage / hourly_ordinary_wage | 1일통상임금 / 통상시급 |
| raw_total / total_expense / corp_card_deduction | 자격수당합계 / 여비총액 / 법인카드차감액 |
| daily_applied_wage / applied_daily_allowance | 적용1일임금 / 적용1일휴업수당 |
| gov_support_total / company_topup_total | 고용보험지원액 / 사업주차액보전액 |
| daily_applied_benefit / temp_disability_pay | 1일산재휴업급여 / 휴업급여합계 |
| daily_avg_wage / annual_wage_basis | 산재1일평균임금 / 급여기초연액(365일) |
| monthly_pension / lump_sum_pay | 월장해보상연금 / 장해보상일시금 |
| survivor_lump_sum / funeral_benefit | 유족보상일시금 / 장의비·장의비(120일분) |

위 표의 통상임금·급여 이름은 문서 라벨의 전사 결과입니다. 법령 적용 확인을 대신하지 않습니다.
bonus는 기본 facts 및 line_items에서 확인하며 별도의 STATEMENT_LABELS 키로 추가하지 않았습니다.

### 상세 날짜: DATE_LABELS

| 표준 field | 연결 표현 |
| --- | --- |
| pay_period | 귀속연월, 귀속월, 급여기간, 지급대상기간 |
| payment_date | 지급(결정)일, 임금지급일, 급여지급일, 지급일 |
| issue_date | 발행일자, 발행일, 작성일 |
| hire_date | 입사일, 입사일자 |
| retirement_date | 퇴직일자, 퇴직일 |
| retire_date | 퇴사일, 퇴직일자, 퇴직일 |
| trip_start / trip_end | 출장시작일 / 출장종료일 |
| shutdown_start / shutdown_end | 휴업시작일 / 휴업종료일 |
| dismissal_date | 해고일자, 해고일 |
| leave_start / leave_end | 휴가시작일 / 휴가종료일 |
| accident_date | 재해발생일, 사고일자 |
| care_start / care_end | 요양시작일 / 요양종료일 |
| cure_date | 치유(판정)일, 치유일 |
| death_date | 사망일자, 사망일 |

retirement_date와 retire_date의 겹치는 기존 이름은 호환성을 위해 이번에 통합하지 않았습니다.

### 근무일지: _work_role()

| 내부 역할 → 반환 값 | 열·라벨 표현 |
| --- | --- |
| date → date | 일자, 날짜, 근무일, 근무일자 |
| in → check_in | 출근, 출근시간, 출근시각, 시작 |
| out → check_out | 퇴근, 퇴근시간, 퇴근시각, 종료 |
| break → breaks | 휴게, 휴게시간, 휴식, 휴식시간, 쉬는시간, 휴게1·휴게2 등 |
| break → breaks(확인 필요) | 점심시간, 중식시간, 식사시간 |

식사 시간 라벨은 meal_time_requires_confirmation을 남깁니다. 근무 중 식사·대기인지 실제 휴게인지는 판단하지 않습니다.
익일·다음날·24:00은 시각 해석 표현이며 동의어 분류나 법적 연장근로 판단과 별개입니다.

### 용도별 변수와 팀 연결 경계

| 변수·함수 | 용도 | 주의 |
| --- | --- | --- |
| RULES / ALIASES | 값 추출 | 값 형식·문맥·표 위치를 함께 확인 |
| ITEM_NAMES / ITEM_ALIASES | 지급·공제 항목 이름과 분류 | 법적 임금 성격 확정 아님 |
| STATEMENT_TYPES | 문서 표제 분류 | 금액 동의어 사전과 별개 |
| STATEMENT_LABELS / DATE_LABELS | 상세 금액·날짜 | 지급일·발행일·귀속기간을 혼동하지 않음 |
| CONTRACT_ITEMS / PAYSLIP_ITEMS | 항목 기재 여부 점검 | 값 추출 성공이나 법적 적정성 확인과 다름 |
| TOPICS(template_search.py) | 공식 서식 검색어 확장 | 검색에서 연결되어도 값 추출에서 반드시 연결되는 것은 아님 |

기재 여부 점검에도 보너스·상여·식사 시간 표현을 반영하되 계약서의 해당 항목은 확인 필요로 표시합니다.
TOPICS에는 보너스·점심시간 등이 이미 포함되어 있어 이번에는 검색 사전을 중복 확장하지 않았습니다.
M1은 기본 facts·상세 정보·needs_review·repeat_groups를 전달하고, M2와 중앙 Agent가 적용 법령·계산 입력을 확정합니다.
M3에는 새 Agent나 자동 외부 API 호출을 추가하지 않았습니다.

검증: 표준 라벨·별칭·OCR·근무일지·기재 점검·반복 행 보존과 미적용/과거/미지급 문맥을 테스트합니다.
2026-12-09 검증 결과: 동의어 관련 31개 통과, OCR 통합 검사를 포함한 전체 531개 통과.
외부 API 경로는 모의 응답으로 검증했으며 이번 작업에서 과금 API를 호출하지 않았습니다.
이번 매칭율 개선은 회귀 테스트로 확인한 지원 범위 확대이며 실제 업무 문서 전체의 정확도 상승 수치는 별도 평가가 필요합니다.

## 근무일지 날짜·행 단위 추출

기존 기본 Tool/CLI에서 근무일지·근태기록·출퇴근기록·근무기록·출근부를 읽으면
`data.work_log`에 날짜·출근·퇴근·휴게 구간을 행 단위로 반환합니다. 공통 5개 키,
기존 facts와 kind(contract/payslip/unknown), 공개 함수와 의존성은 유지합니다.
근무일지는 기존 kind가 unknown일 수 있으며 work_log.applied/document_type으로 구분합니다.
새 Agent나 API 호출은 추가하지 않았고, 법적 판단·연장근로 분류·수당 계산은 하지 않습니다.

지원 입력은 날짜와 명시적 출근/퇴근/휴게 라벨이 있는 한 줄, 구간 표기(09:00~18:00),
머리글이 있는 파이프/탭 표, 기존 DOCX 표, 날짜 토큰·열 머리글이 있는 OCR 표입니다.
OCR은 평탄한 텍스트 순서보다 같은 행·열의 좌표를 사용하며 비고 열의 시각은 퇴근에 대입하지 않습니다.
연도까지 있는 날짜를 기본으로 지원하고 월/일만 있으면 문서에 명시된 연도가 하나일 때만 연결합니다.
연도·열·시각을 확정할 수 없으면 null과 확인 사유를 남깁니다.
머리글 없는 표, 줄바꿈으로 행이 분리된 표, 날짜가 없거나 여러 개인 OCR 행은 완전 복원하지 않습니다.

work_log.records의 각 행은 row_id, date/date_raw, check_in/check_out,
check_in_day_offset/check_out_day_offset, breaks, page/row, source_location/token_ids,
마스킹된 raw_text, extraction_method, needs_review/review_reasons를 포함합니다.
row_id는 위치 기준·쪽(또는 DOCX 블록)·행 식별자이며 동일 날짜·시각의 반복 행도 보존합니다.
DOCX의 page는 실제 인쇄 쪽수가 아닌 기존 논리 블록 번호이며 source_location에서 표·행을 확인합니다.

익일/다음날/24:00이 명시된 퇴근은 다음날 후보로 기록하고 확인 필요로 표시합니다.
퇴근 시각이 출근보다 이르지만 익일 표시가 없으면 자정 넘김 후보로만 표시하고 day_offset은 null입니다.
복수 휴게시간은 모든 구간을 보존하고 multiple_breaks_confirmation을 표시합니다.
breaks의 crosses_midnight/next_day_explicit은 해당 구간의 시각 관계와 명시 표현만 나타냅니다.
퇴근 빈칸·누락은 missing_check_out과 null, 잘못된 시각은 invalid_check_out으로 구분합니다.
같은 출퇴근 시각, 해석하지 못한 휴게 표기, OCR·DOCX의 행 대응도 확인 필요로 표시합니다.
없는 휴게를 0분으로 가정하거나 날짜·퇴근 시각·실제 근로시간을 생성하지 않습니다.

기록이 있으면 facts가 없어도 success일 수 있습니다. 확인 사유는 missing_inputs에도 반환합니다.
페이지 읽기·시간 초과 시 기존 PDF 중간 결과 보존 경로에도 완료된 work_log 기록을 포함합니다.
행 추출에 예외가 생기면 기존 facts를 보존하고 error로 표시합니다.
통합 담당자는 work_log를 선택적 상세 정보로 처리하고 법령 매칭·계산 입력 확정은 중앙 Agent에서 수행합니다.

## 급여 상세 추출과 선택적 OpenAI 연결

기본 Tool은 로컬 분석을 유지합니다. `data.statement_details`에 문서 종류 후보,
핵심 금액 후보 목록, 날짜, 지급·공제 항목과 산술 점검을 추가했습니다.
날짜의 `payment_date`(지급일), `issue_date`(발행일), `pay_period`(귀속연월)는 별개입니다.
항목에는 분류·명칭·금액·페이지·마스킹된 근거·확인 필요 여부가 있습니다.
`arithmetic`은 기재 수치의 합계 관계만 점검하며 법적 지급 의무를 판단하지 않습니다.
부분 인식·여러 금액 후보는 오류로 확정하지 않습니다. 기존 `kind`와 공통 응답 키는 유지합니다.

12종 명세서 유형을 `statement_details.document_type`으로 구분하고 전용 금액 라벨을
연결합니다. 문서 첫 표제를 본문의 수당 언급보다 우선하며 유형 후보·확인 필요 표시는 유지합니다.
출장·휴업·휴가·요양의 시작/종료일, 퇴사·해고·재해·치유·사망일을 별도 날짜로 반환합니다.
여비·가산임금·산재급여·연금·자격수당·조정 등의 분류 열도 항목 연결에 사용합니다.
숫자가 여러 개인 행은 명시적인 금액 열로 좁히고, 근거가 없으면 자동 선택하지 않습니다.
음수 조정 금액은 부호를 보존하며 원문 확인이 필요합니다. `z급`은 구분 열 머리글의
위치 근거가 있을 때만 지급 후보로 연결합니다.
개인정보 검사도 토큰 출현 위치를 사용하므로 사번 속 `0`과 별도 세액 `0`을 구분합니다.
급여 외 11종은 각 3건의 무훼손 합성 PDF로 검증했습니다. 훼손 문서·실제 업무 서식이나
모든 중복 행에 대한 정확도 보증은 아니며, 개인정보 자동 마스킹의 지원 범위도 동일합니다.

훼손된 OCR 표는 일관된 글자 기울기가 확인되는 경우 연결용 좌표만 회전 보정합니다.
`source_locations`에 공개하는 픽셀 좌표와 OCR 원문은 바꾸지 않습니다.
긴 금액·날짜 라벨은 높은 유사도와 다른 필드와의 구분이 있을 때만 후보로 연결합니다.
이때 숫자가 다른 라벨은 연결하지 않으며, `ocr_label_corrections`에 확인 필요 표시를 남깁니다.
짧거나 모호한 라벨·읽히지 않는 숫자는 추측하지 않습니다. 단계 1~5의 평가는 동일한 12종
내용에 훼손만 바꾼 60건의 개발 표본이며, 특히 심한 훼손의 OCR 결과는 원본 대조가 필요합니다.
같은 항목명·금액이라도 서로 다른 행·페이지의 기재는 보존합니다. 반복 후보는 원본 대조가 필요합니다.

### 임금명세서 반복 행 보존

`statement_details.line_items`는 값이 같아도 출현 위치가 다르면 별도 항목으로 반환합니다.
각 항목의 occurrence_id와 row/token_ids, page로 원문 위치를 구분합니다.
텍스트·DOCX는 문자 출현 위치와 논리 행, OCR은 항목명·금액 토큰 위치를 사용합니다.
기존 facts·공통 5개 키·실행 명령은 유지합니다.

동일 이름·금액·단위의 후보가 여러 개이면 repeat_groups에 묶고, 각 항목에
possible_repeat=true, needs_review=true, repeated_item_requires_confirmation,
automatic_sum_allowed=false를 표시합니다. 지급·공제 등 분류가 달라도 동일 후보가 반복되면 확인이 필요합니다.
이는 중복 지급 확정이 아니라 서로 다른 지급 행인지 요약란·이월·재기재인지 확인하라는 의미입니다.
확인 안내는 기본 응답의 missing_inputs에도 반환합니다. 반복 자체를 오류·체불로 판단하지 않습니다.

반복 후보가 있는 분류의 item_sum 산술 점검은 incomplete, observed_sum=null로 반환하며 합산하지 않습니다.
null은 0원이 아니라 합산을 보류했다는 의미입니다. 문서에 명시된 지급총액−공제총액 관계 점검과
반복이 없는 분류의 기존 산술 점검은 유지합니다.

이미지 API 보완에서도 다른 페이지·이미지·bbox의 후보는 보존하고 supplemented_details.repeat_groups로 표시합니다.
같은 이미지의 동일 bbox·항목·금액을 그대로 재전달한 관찰만 중복 제거합니다.
기본 결과와 API의 대응이 불확실한 후보는 자동으로 같은 행이라고 병합하지 않습니다.
repeat_groups.count는 보존한 출현·보완 후보 수이며 실제 지급 횟수가 아닙니다.
텍스트 API 결과의 반복 후보는 api_result.repeat_groups로 표시하고, 모델 후보를 실제 행으로 확정하지 않습니다.
기본 결과 자동 덮어쓰기와 반복 항목의 자동 합산은 하지 않습니다.

API 설정은 `C:\Second_Project\3_analytics\.env`에서 읽습니다. 기존 파일을 덮어쓰지 말고
`OPENAI_API_KEY`, `M3_OPENAI_MODEL`을 추가하세요. 다른 경로는 `--env-file`로 지정합니다.
환경변수가 파일보다 우선하며 `.env` 내용을 환경변수로 자동 주입하지 않습니다.
기존 루트 `.gitignore`의 `.env` 규칙이 하위 파일에도 적용됩니다. 키를 코드·로그·채팅에 남기지 마세요.
OpenAI 연결은 표준 라이브러리를 사용하므로 SDK 추가 설치가 필요 없습니다.

```powershell
# 로컬 검토용 마스킹 텍스트 생성. 기존 출력 파일은 덮어쓰지 않습니다.
.\3_analytics\.venv\Scripts\python.exe -B .\3_analytics\precision.py "C:\문서\급여.pdf" --prepare-openai "$env:TEMP\payroll-review.txt"
# 생성 파일을 직접 열어 이름·사번·주소 등 잔여 개인정보를 제거하고 검토한 다음 실행
.\3_analytics\.venv\Scripts\python.exe -B .\3_analytics\precision.py "C:\문서\급여.pdf" --openai --reviewed-text "$env:TEMP\payroll-review.txt" --privacy-reviewed --timeout 60
```

키가 있어도 기본 Tool은 API를 호출하지 않습니다. 위의 명시적 요청은 실제 과금될 수 있습니다.
전송하는 것은 검토·재마스킹한 텍스트뿐이며 PDF·이미지는 업로드하지 않습니다.
Responses API에 `store=false`를 요청하지만 서비스의 별도 보관 정책까지 의미하지는 않습니다.
마스킹은 지원 패턴에 한정되므로 검토 확인 플래그를 자동으로 켜지 마세요.
API 결과는 `data.api_result`의 확인 필요 후보이며 `basic_result`를 자동 덮어쓰지 않습니다.
인증·모델·네트워크·응답 근거 검증 실패 시 기본 결과를 보존합니다.
`api_failure_stage`, `http_status`, 허용된 `api_error_code`만 진단에 사용하고 HTTP 본문은 출력하지 않습니다.
프로그램에서는 `precision.analyze_document_with_openai`를 명시적으로 호출할 수 있습니다.

`extract_document_facts(file_id, file_path=None)` 시그니처와 공통 응답 5개 키를 유지합니다.
현재 기준 규칙 파일은 루트 `RULES.md`입니다. 이전 `GIT_RULES.md`는 없습니다.

## 기능 파일 7개 구조

| 파일 | 역할 |
| --- | --- |
| extract.py | 기본 분석 진입점·개인정보 마스킹·사실 추출·공통 응답 |
| document_readers.py | 이미지·DOCX 검사/읽기·기본 PDF·이미지 OCR |
| document_check.py | 공통 점검 모델·계약서/명세서 점검·정밀 제안·결과 비교 |
| granite_reader.py | 선택적 Granite 모델의 문서 구조 인식 |
| precision.py | 정밀 Tool·별도 실행·잠금·시간 제한·기본 결과 보존 |
| template_search.py | 공식 표준서식 검색 |
| calc.py | 확인된 수치·법령 결과를 이용한 계산 |

계약서와 급여명세서 규칙은 document_check.py의 CONTRACT_ITEMS / PAYSLIP_ITEMS로
구분합니다. 공통 모델·후보 추출은 같은 파일 안에서 재사용합니다.
파일 수를 줄이기 위해 점검·비교 파일은 길어졌지만 영역별 주석과 함수로 구분했습니다.
기본 분석은 통합 후에도 Granite/Torch를 import하지 않습니다.
기존 공개 함수 이름·인자·공통 응답·CLI와 samples/tests의 실행 파일 이름을 유지했습니다.
배포 설명은 이 문서 하단에 통합했습니다. reference·샘플·결과·테스트 자료는 보존합니다.

## 기본 분석: 설치와 실행

아래 명령은 모두 PowerShell의 `C:\Second_Project`에서 실행합니다.
현재 기본 환경은 `3_analytics/.venv`, 선택 Granite 환경은 그 안의
`granite-runtime`이며 둘 다 Python 3.12.16입니다. 실행 파일을 직접 지정하므로
가상환경 활성화는 필요하지 않습니다. 현재 기본 환경에는 pip 모듈이 없으므로
`python -m pip` 대신 설치된 `uv`의 `uv pip`를 사용합니다.

### 새 PC에서 기본 환경 설치

Python 3.12와 uv를 먼저 준비하고 `uv --version`으로 확인합니다.
아래 환경 생성은 `.venv`가 없는 새 PC에서만 실행합니다.
기존 환경에는 생성 명령을 다시 실행하지 말고 다음 실행 절차를 사용합니다.

```powershell
Set-Location C:\Second_Project
uv venv .\3_analytics\.venv --python 3.12
uv pip install --python .\3_analytics\.venv\Scripts\python.exe -r .\3_analytics\requirements.txt --cache-dir .\3_analytics\.venv\uv-cache
```

`3_analytics/requirements.txt`는 M3 단독 분석·테스트에 필요한 설치 명세입니다.
루트 `requirements.txt`는 팀 공통 명세로 별도 관리합니다. Granite 추가 패키지는
기본 설치에 포함하지 않습니다. 기본 분석은 OpenAI·LangSmith API 키가 필요 없습니다.
OCR 모델이 없는 PC에서는 첫 OCR 실행에 모델 다운로드와 인터넷 연결이 필요합니다.

### 현재 설치된 기본 환경에서 실행

```powershell
.\3_analytics\.venv\Scripts\python.exe -B .\3_analytics\extract.py .\3_analytics\samples\privacy_contract.pdf --file-id f_local_001
# 실제 문서를 사용할 때는 PDF 경로를 자신의 파일 경로로 교체
.\3_analytics\.venv\Scripts\python.exe -B .\3_analytics\extract.py "C:\문서\근로계약서.pdf" --file-id f_local_001
```

두 번째 경로는 예시이므로 실제 파일이 있어야 합니다. 결과는 터미널의 JSON에서
`status`, `data.facts`, `missing_inputs`, `error`를 확인합니다.

### 설치 상태와 회귀 테스트 확인

```powershell
uv pip check --python .\3_analytics\.venv\Scripts\python.exe --cache-dir .\3_analytics\.venv\uv-cache
.\3_analytics\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --basetemp=3_analytics/.venv/readme-test-tmp 3_analytics/tests
```

실제 OCR 통합 테스트까지 포함하려면 테스트 전에 `$env:RUN_OCR_INTEGRATION = "1"`을
설정하고 끝난 뒤 `Remove-Item Env:\RUN_OCR_INTEGRATION`으로 해제합니다.

CLI는 원문 전체 대신 마스킹 후 추출한 근로 관련 사실만 표시합니다.
제품 코드에는 고정 샘플 응답이 없습니다. 계산은 `calc.py`에서 별도 수행합니다.

## 처리 순서

1. Input: Pydantic으로 파일 ID·경로 검사. ID만 받으면 경로 보완 요청.
2. _validate_file: PDF/JPG/JPEG/PNG/DOCX·20MB 제한과 형식별 검사.
3. _read_document: PDF는 pypdf 직접 추출, 이미지는 OCR, DOCX는 본문·표 읽기.
4. PDF 텍스트가 없는 페이지와 이미지는 기본 RapidOCR PP-OCRv5 한국어 모델로 읽기.
   일부 텍스트와 큰 이미지가 함께 있으면 기존 결과를 보존하고 OCR 확인 대상으로 표시.
5. _mask_pages: 이름·주민번호·전화·이메일·계좌·주소의 지원 패턴 가리기.
   페이지에서 발견한 이름은 다른 페이지에서도 가립니다.
6. _facts: 마스킹된 텍스트에서 임금·시간·기간을 규칙으로 추출.
7. Response: 공통 ToolResponse와 같은 JSON 형식으로 반환.

추출 규칙은 extract.py의 RULES에만 추가합니다. 원문 인용(raw_text)은 마스킹된
텍스트에서 나온 발췌이며 PDF 페이지 번호는 1부터 시작합니다.
OCR 값에는 extraction_method=ocr, needs_review=true가 표시됩니다.

## JPG·PNG·DOCX 분석과 위치 정보

```powershell
.\3_analytics\.venv\Scripts\python.exe -B .\3_analytics\extract.py .\3_analytics\samples\privacy_contract.png
.\3_analytics\.venv\Scripts\python.exe -B .\3_analytics\extract.py .\3_analytics\samples\privacy_contract.jpg
.\3_analytics\.venv\Scripts\python.exe -B .\3_analytics\extract.py .\3_analytics\samples\privacy_contract.docx
```

추출·마스킹·서식 점검·공통 응답 5개 키와 공개 함수 시그니처는 유지합니다.
data 내부에 source_format, location_basis, source_locations, reader_backend를 추가했습니다.
다른 담당 폴더와 공통 모델·루트 requirements는 수정하지 않았습니다.

| 입력 | 기본 처리 | page / pages의 의미 |
| --- | --- | --- |
| PDF | 기존 텍스트 추출 + 빈 페이지 OCR | 실제 PDF 쪽 번호·쪽 수 |
| JPG/JPEG/PNG | 방향 보정·투명 배경 처리 후 OCR | 한 이미지=1 |
| DOCX | ZIP/XML에서 본문 문단·표 행·머리글·바닥글 추출 | 인쇄 페이지가 아닌 논리 블록 번호·개수 |

DOCX는 location_basis=docx_block입니다. fact.page에 해당하는 source_locations 항목에서
part, paragraph 또는 table/row를 확인합니다. physical_page는 null입니다.
DOCX 인쇄 페이지를 알 수 없는데 임의 쪽 번호로 표시하지 않도록 Agent·화면 담당자에게 전달해야 합니다.
calc.py의 document_evidence에도 이 위치 기준과 문단·표 행 정보를 보존합니다.
DOCX의 fact는 text 추출이지만 표 대응·위치 원본 확인을 위해 needs_review=true입니다.

document_readers.py는 파일 형식 검사와 DOCX 읽기를 담당합니다.
이미지 형식을 확인하고 2천만 화소·한 변 20000픽셀을 제한합니다.
DOCX는 압축 해제 크기 80MB, XML 하나 8MB, 내부 파일 2000개, 추출 블록 2000개를 제한합니다.
XML 외부 선언·매크로·암호화는 거부하고 파일을 디스크에 압축 해제하거나 외부 링크를 읽지 않습니다.
표 행의 셀은 ':'로 이어 기존 항목 추출 규칙과 마스킹을 재사용합니다.

DOCX의 삽입 이미지·텍스트 상자·특수 콘텐츠·중첩 표·각주/미주는 완전 추출하지 않습니다.
발견하면 error와 missing_inputs에 확인 필요를 표시하고 이미 읽은 facts는 보존합니다.
이때 발견하지 못한 계약 항목을 곧바로 missing으로 확정하지 않습니다.
복잡한 Word는 사용자가 PDF로 변환해 분석할 수 있습니다. 구형 .doc와 .docm은 지원하지 않습니다.

샘플 3개는 가상 개인정보를 포함합니다. 실제 OCR·DOCX 읽기와 마스킹을 한 번에 확인하려면:

```powershell
.\3_analytics\.venv\Scripts\python.exe -B .\3_analytics\samples\verify_document_formats.py
```

결과는 samples/results/document_formats의 png_analysis.json / jpg_analysis.json /
docx_analysis.json에 저장됩니다. facts의 월급 2500000원, 마스킹 여부,
source_format/location_basis/source_locations, reader_backend를 확인하세요.
기본 의존성 설치 후에는 형식별 추가 패키지·OpenAI 키가 필요하지 않습니다.

## 선택 기능: Granite Docling V2 2B

공식 모델: https://huggingface.co/ibm-granite/granite-docling-v2-2b
확인일: 2026-12-07. 페이지 이미지 → DocLang → Docling 문서 구조로 읽는 방식을 반영했습니다.
granite_reader.py는 텍스트·표의 읽기 순서, 표 행·열·병합 범위와 위치 메타데이터를 연결합니다.
이는 문서 인식 모델이며 Agent·법령 판단·계산 기능이 아닙니다.

기본값은 기존 RapidOCR입니다. --ocr-backend granite를 선택한 경우에만 이 경로를 사용합니다.
PDF는 전체 페이지를 이미지로 렌더링해서 읽고 JPG/PNG는 직접 읽습니다.
DOCX는 선택과 관계없이 native_docx 경로를 유지합니다. Granite가 DOCX 파일을 직접 읽는 방식이 아닙니다.
DocLang의 특별 토큰을 유지하여 해석하고 출력 제한 도달·미완결 결과는 실패로 처리합니다.
추출된 텍스트는 기존 마스킹을 거치며, 위치 메타데이터에는 인적사항 텍스트를 복제하지 않습니다.
모든 모델 인식 fact는 extraction_method=ocr, needs_review=true입니다.
source_locations.elements는 모델이 추정한 구조이며 실제 문서 좌표·셀 관계를 보증하지 않습니다.
셀 row/column은 0부터 시작하고 DOCX 논리 page는 1부터 시작합니다.

2026-12-07 이 PC의 별도 환경 .venv/granite-runtime에 CPU용 PyTorch·Transformers·Docling을
설치하고 .venv/granite-model에 고정 리비전 가중치를 내려받았습니다.
CPU는 i5-1340P(논리 프로세서 16개), RAM 31.6GiB, GPU는 Intel Iris Xe이며 CUDA는 없습니다.
샘플 실제 실행 결과는 samples/results/granite_local/report.json에 기록합니다.
이 테스트는 한정된 가상 샘플이며 모든 계약서·표·손글씨에 대한 정확도 검증이 아닙니다.
이 PC에서 PNG 샘플 한 장은 모델 로딩 29.91초, 분석 240.33초,
최대 작업 메모리 11470.6MiB(약 11.2GiB)였습니다. 월급 2500000원,
근무시간 09:00~18:00, 휴게시간 12:00~13:00 추출과 샘플 개인정보 미노출 검사를 통과했습니다.
이 측정은 CPU·4개 계산 스레드의 한 번 실행이며 PDF·전체 레이아웃 품질을 검증한 결과는 아닙니다.
기본 실시간 분석은 RapidOCR를 유지하고 구조가 복잡한 문서의 선택 실험에 활용할 수 있습니다.
requirements-granite.txt는 선택 환경의 설치 명세이며 공통 의존성에 자동 추가하지 않습니다.

설치된 환경에서 다시 실행:

```powershell
.\3_analytics\.venv\granite-runtime\Scripts\python.exe -B .\3_analytics\samples\run_granite_local.py --sample png --threads 4
```

--sample pdf는 기존 2쪽 샘플 PDF, --sample both는 PNG와 PDF 모두를 실행합니다.
CPU에서는 오래 걸릴 수 있으므로 기본값은 PNG 한 장입니다.
script는 로딩 시간·분석 시간·최대 작업 메모리·월급 추출·샘플 개인정보 미노출을 검사합니다.
기본 RapidOCR 환경은 그대로 유지하며 가중치·패키지 캐시는 Git 무시 대상 .venv 안에 있습니다.
environment.json은 실제 PC·설치 버전 기록, png_analysis.json은 마스킹된 공통 응답,
report.json은 성공 여부·처리 시간·최대 작업 메모리 기록입니다.

### 새 PC에서 선택 Granite 환경 설치

기본 환경 설치 후 별도 환경이 없을 때만 첫 줄을 실행합니다.
CPU용 Torch를 먼저 설치하고 M3 기본 명세와 Granite 추가 명세를 함께 설치합니다.
다음은 새 환경을 구성하는 명령이며, 현재 설치된 환경의 버전을 변경하라는 뜻이 아닙니다.

```powershell
uv venv .\3_analytics\.venv\granite-runtime --python .\3_analytics\.venv\Scripts\python.exe
uv pip install --python .\3_analytics\.venv\granite-runtime\Scripts\python.exe torch==2.15.0 torchvision==0.29.2 --index https://download.pytorch.org/whl/cpu --cache-dir .\3_analytics\.venv\uv-cache
uv pip install --python .\3_analytics\.venv\granite-runtime\Scripts\python.exe -r .\3_analytics\requirements.txt -r .\3_analytics\requirements-granite.txt --cache-dir .\3_analytics\.venv\uv-cache
.\3_analytics\.venv\granite-runtime\Scripts\hf.exe download ibm-granite/granite-docling-v2-2b --revision 1188de9c73d1944d15bbd03ea8691fffe9d1ac09 --include "*.json" --include "*.jinja" --include "*.safetensors" --local-dir .\3_analytics\.venv\granite-model --cache-dir .\3_analytics\.venv\hf-cache
```

### 현재 설치된 Granite 환경에서 직접 실행

이미 환경과 모델이 있으면 재설치·재다운로드 없이 아래만 실행합니다.

```powershell
$env:M3_GRANITE_MODEL_DIR = (Resolve-Path .\3_analytics\.venv\granite-model).Path
$env:M3_GRANITE_DEVICE = "cpu"
.\3_analytics\.venv\granite-runtime\Scripts\python.exe -B .\3_analytics\extract.py .\3_analytics\samples\privacy_contract.png --ocr-backend granite
```

이 명령은 기본 분석과 별개인 직접 실험이며 CPU에서 수 분 걸릴 수 있습니다.
기본 결과를 보존하며 비교하려면 아래 `precision.py --run` 절차를 사용합니다.

### 2026-12-08 로컬 설치 대조 결과

기본 환경의 기본 명세 설치를 `uv pip install ... --dry-run --offline`으로 검증했을 때
변경 예정 패키지가 없었습니다. 현재 기본 환경에는 과거 IDE 확인용 Granite 패키지도
설치되어 있지만 기본 분석에서는 이를 불러오지 않습니다.
Granite 환경의 CPU Torch 설치도 변경 예정이 없었습니다.
후속 설치 작업에서 Granite 환경의 NumPy를 2.5.4 → 2.5.5로 맞추고
reportlab 4.4.9를 추가했습니다. 두 명세를 함께 적용하는 dry-run 결과도
변경 예정 패키지가 없으며, 설치된 패키지의 호환성 검사를 통과했습니다.
두 requirements 파일의 버전은 변경하지 않았습니다.

```powershell
uv pip check --python .\3_analytics\.venv\granite-runtime\Scripts\python.exe --cache-dir .\3_analytics\.venv\uv-cache
```

공식 예제의 최소 Transformers 버전은 5.23.0입니다. 장치별 Torch 설치와 메모리·처리 시간은
별도 확인해야 합니다. 지원되는 CUDA 환경을 준비한 경우 device를 cuda로 바꿀 수 있습니다.
가중치 다운로드 단계만 인터넷을 사용하고 추론은 local_files_only=True,
trust_remote_code=False로 로컬 모델만 읽습니다. 문서 원본을 Hugging Face 추론 API로 보내지 않습니다.
선택 의존성·가중치가 없으면 실패로 반환하고 다른 엔진으로 조용히 대체하지 않습니다.
실제 팀 공통 환경에 도입할지는 팀과 의존성 합의가 필요합니다.

기본 extract_document_facts Tool은 이제 환경 변수와 무관하게 기존 경로만 실행합니다.
M3_OCR_BACKEND로 기본 Tool을 전환하던 방식은 사용하지 않습니다.
개발 CLI의 --ocr-backend granite는 명시적 직접 실험용이며 운영 정밀 요청은 아래 도구를 사용합니다.

## 기본 분석 유지·정밀 분석 제안·차이 비교

기본 응답 data.precision_suggestion에서 recommended, reasons, target_pages 또는
target_blocks, requires_conversion, next_action을 확인합니다. automatic_execution은 항상 false입니다.
판독 불가·매우 적은 OCR 글자·손상 문자·동일 항목의 다른 값·다열/병합 표·부분 읽기 실패를
근거로 제안합니다. 항목 미발견이나 OCR 사용 자체만으로 정밀 분석을 제안하지 않습니다.
여러 금액은 합법적인 기간별 차이일 수 있어 위법·오류로 판정하지 않습니다.
DOCX는 블록 번호를 표시하고 원본을 PDF/이미지로 변환하도록 안내합니다.

새 공개 Tool: precision.py의
`analyze_document_precisely(file_id, file_path=None, pages=None, timeout_seconds=600)`.
기존 Tool 시그니처·공통 응답 5개 키는 유지하며 Agent는 추가하지 않았습니다.
이 Tool은 기본 분석을 다시 수행한 뒤 선택한 페이지를 별도 프로세스에서 정밀 분석합니다.
M3_PRECISION_ENABLED=1 설정과 명시적인 호출이 있어야 실행합니다. 기본값은 비활성화입니다.
기본 최대 3쪽·시간 제한 600초(호출 시 1~1800초)·같은 잠금 폴더 동시 작업 1개입니다.

```powershell
# 기본 결과와 제안만 확인: 모델을 실행하지 않음
.\3_analytics\.venv\Scripts\python.exe -B .\3_analytics\precision.py .\3_analytics\samples\privacy_contract.png

# 정밀 결과 비교: 현재 CPU에서 수 분 소요
$env:M3_PRECISION_ENABLED = "1"
.\3_analytics\.venv\Scripts\python.exe -B .\3_analytics\precision.py .\3_analytics\samples\privacy_contract.png --run --pages 1 --timeout 600
Remove-Item Env:\M3_PRECISION_ENABLED
```

응답 data.basic_result는 기본 Tool 응답을 그대로 보존합니다.
data.precision_result는 Granite 응답, data.comparison은 선택 페이지의 facts 비교입니다.
comparison.rows의 status:

- same: 값·단위가 일치. 정확성 검증 완료라는 의미는 아님.
- different: 값 또는 단위가 다름.
- multiple_values: 같은 항목·위치에서 여러 값이 발견됨.
- only_basic / only_precision: 한쪽에서만 발견. 실제 부재를 확정하지 않음.

양쪽 fact의 raw_text·위치를 보존하며 selected_value는 항상 null입니다.
automatic_overwrite=false이고 기본 facts를 수정하거나 계산 입력으로 자동 전달하지 않습니다.
부분 페이지 정밀 결과와 문서 전체 체크리스트 상태는 직접 비교하지 않습니다.
실패·시간 초과·사용 중·서버 설정 누락에도 basic_result는 남습니다.
precision_state에서 completed/incomplete/disabled/unavailable/busy/timed_out/failed 등을 구분합니다.
분석 중 파일이 바뀌면 비교하지 않습니다. M1은 업로드 원본을 변경 불가하게 관리해야 합니다.

원본 SHA-256은 기본 분석 **시작 전**에 만들고, 기본 분석 직후·정밀 분석 직전·
정밀 실행 슬롯 획득 후 프로세스 시작 직전·정밀 분석 직후·비교 결과 반환 전에 확인합니다.
정밀 분석 후 해시를 새 기준으로 삼지 않고 최초 해시와 계속 대조합니다.
해시를 읽는 동안 파일 식별 정보·크기·수정 시각이 바뀌어도 변경으로 처리합니다.

변경 감지는 status=error, data.precision_state=source_changed로 반환합니다.
삭제·권한 오류 등으로 해시를 확인하지 못하면 source_unavailable로 반환합니다.
두 경우 모두 data.basic_result의 기존 facts·쪽 번호·마스킹·부분 실패 정보를 그대로 보존하고,
precision_result와 comparison은 null, automatic_overwrite는 false로 유지합니다.
오류·missing_inputs에는 원본 재확인·재업로드를 안내하고 예외 원문·파일 경로는 복제하지 않습니다.
정밀 작업 자체가 시간 초과나 오류로 끝나도 원본 변경 여부를 확인합니다.
기본 분석 전부터 원본을 읽지 못한 경우에는 보존할 기본 결과가 없습니다.

해시 검사는 검사 시점의 내용을 대조하는 방식입니다. 검사 사이에 변경됐다가 같은 내용으로
복구되는 모든 상황을 감지하는 파일 잠금은 아니므로 M1의 원본 불변 보관도 함께 필요합니다.

모델을 다시 실행하지 않는 빠른 차이 확인:

```powershell
.\3_analytics\.venv\Scripts\python.exe -B .\3_analytics\samples\verify_precision_review.py
```

실제 저장된 동일 PNG 샘플의 두 분석 결과와 별도의 260만원 테스트 변경값을 구분해서 비교합니다.
samples/results/precision/review_demo.json에서 기본 250만원 보존·차이 표시·자동 선택 없음을 확인합니다.
comparison_live.json은 새 정밀 Tool을 실제로 실행해 저장한 결과입니다.

코드 역할: document_check.py는 항목 점검·제안·비교를,
precision.py는 Tool·서버 설정·동시 실행 잠금·자식 프로세스·시간 제한을 담당합니다.
추가 패키지는 없으며 기본 환경에서 Granite를 import하지 않습니다.
M1 tools.py에 새 함수를 등록하는 작업과 작업 대기열·화면은 별도 담당 범위라 수정하지 않았습니다.
배포 환경 변수·API/작업 워커 분리·미구현 운영 범위는 [배포 설정](#배포-설정과-담당-경계)를 참고하세요.

## 개인정보 경계

masked=true는 지원 패턴의 자동 마스킹 처리 완료를 의미하며 익명화 보증이 아닙니다.
항상 privacy_review_required=true를 반환합니다. 라벨 없는 이름·주소,
OCR 오인식·특이한 계좌 표기 등은 누락될 수 있으므로 M1이 수동 확인 전
외부 LLM 전송을 차단해야 합니다. 원본 PDF 자체는 수정·삭제하지 않습니다.
파일명·전체 원문·개인정보를 일반 로그에 남기지 않습니다.

## 통합 경계와 현재 한계

- M1의 공통 contracts.py는 수정하지 않았고 M1에서 M3로만 호출합니다.
- M3 Response는 도메인 payload 검증용이며 tests에서 실제 M1 ToolResponse와 대조합니다.
- 파일 저장·안전한 경로와 file_id 매핑은 M1 책임입니다. 경로 문자열을 API 사용자에게
  직접 받지 말고 M1이 허용된 저장소 경로로 변환해 전달해야 합니다.
- 현재 업로드 API와 Agent는 골조라서 실제 업로드 E2E 연결은 아직 아닙니다.
- 자동 마스킹 확인 전 외부 전송 차단은 M1의 별도 연결이 필요합니다.
- sources는 법령 조회 결과가 없으므로 비어 있습니다. 법적 판단은 하지 않습니다.
- success는 일부 사실 추출 성공이며 모든 항목을 읽었다는 의미가 아닙니다.
- OCR 오류는 error이며 부분 추출 사실은 보존합니다. 공백은 empty로 구분합니다.
- 기본급은 원으로 반환하고 월급·시급만 명시된 단위를 씁니다. 기본급을 통상임금으로 간주하지 않습니다.
- 규칙 외 표현·복잡한 표는 누락될 수 있고, 제목이 모호하면 kind=unknown입니다.
- 일부 글자만 텍스트인 혼합 페이지, 회전 문서, 손글씨는 완전 인식을 보장하지 않습니다.
- RapidOCR 최초 실행은 공개 모델을 3_analytics/.ocr_models로 다운로드합니다.
  문서·이미지는 전송하지 않으며 이후 다운로드한 모델을 재사용합니다.

## 표준근로계약서 항목 기재 점검

기존 facts 및 공통 응답 키는 유지하고 data.contract_review만 추가합니다.
공통 ToolResponse.data가 dict이므로 M1 계약 모델·다른 담당 폴더는 수정하지 않았습니다.
M4 표시 연결은 별도 작업이며 contract_review를 아직 화면에서 자동 표시하지 않습니다.

- applied: 근로계약서로 분류되어 항목 점검을 적용했는지.
- legal_judgment_performed: 항상 false. 위법·적법·법정 필수 여부를 판단하지 않습니다.
- reference: 고용노동부 공식 URL, 자료별 SHA-256, 확인일, 참고 범위.
- items: field, label, status, needs_review, evidence(마스킹된 원문·쪽), reference_section.
- document_status: checked / unreadable / type_unconfirmed / not_applicable.

status는 present(기재 확인), missing(기재 미확인·누락 의심), blank(빈칸 확인),
unreadable(판독 한계), needs_review(참조 규정·부분 기재·실제 교부 확인 필요)입니다.
같은 항목에 빈칸과 작성 내용이 함께 있으면 needs_review로 남깁니다.
기재됨은 충분한 내용이나 적법함을 의미하지 않습니다. 누락 의심도 법 위반 판정이 아닙니다.
OCR·빈 페이지·OCR 실패가 있으면 찾지 못한 항목을 missing으로 확정하지 않고
unreadable로 표시합니다. OCR에서 찾은 기재도 needs_review=true입니다.
전체 판독 실패로 문서 종류가 불명확하면 계약서를 가정하지 않고 document_status만 표시합니다.
상위 status는 기존 facts 추출 기준을 유지합니다. empty여도 data.contract_review가 있으면
기재 점검 결과를 볼 수 있습니다. 급여명세서는 계약서 체크리스트를 적용하지 않습니다.

기본 참고 자료를 고용노동부 일반 표준근로계약서로 변경했습니다.
공식 게시물: https://www.moel.go.kr/policy/policydata/view.do?bbs_seq=20250300356
항목 번호의 기준: 공식 첨부 HWP의 일반·유형별 계약서 절 번호.
reference/general_contract_moel_2025.hwp는 공식 첨부 원본입니다.
contract_forms_moel_2025.txt와 contract_forms_catalog.json에 원문 텍스트·절·출처·해시를 기록했습니다.
2026-12-07 공식 첨부를 재다운로드하여 동일한 해시임을 확인했습니다.
더 최근의 고용노동부 일반 배포본은 확인하지 못했으므로 연도만 바꿔 재작성하지 않았습니다.
유형 불명 문서와 유형별 대조 모두 이 개정 서식을 기준으로 합니다.
이전 기관용 PDF·텍스트·출처 JSON과 중복 HTML 작성 안내 자료는 삭제했습니다.

계약기간·개시일, 장소, 업무, 근로·휴게시간, 근무일·휴일, 연차,
임금액·지급일·지급방법, 상여금·기타수당, 사회보험, 교부,
성실 이행·기타 사항의 17개 세부 항목을 확인합니다.
기간의 정함이 없는 계약은 개시일만 있어도 기간 항목의 기재로 인식합니다.
상여금 '없음'도 기재이며, 사회보험의 미선택 체크박스는 추가 확인으로 표시합니다.
이 목록 전체가 모든 사용자에게 법정 필수라는 뜻은 아닙니다.

로직은 extract.py가 마스킹 후 document_check.py를 호출합니다.
새 기재 항목은 document_check.py의 CONTRACT_ITEMS에 별칭·공식 서식 절 번호를 등록하고
회귀 테스트를 추가합니다. 숫자 사실 추출 RULES와는 역할이 다르므로 섞지 않습니다.
기본 처리는 로컬 기준 서식을 읽으며 매번 인터넷을 조회하지 않습니다.

```powershell
.\3_analytics\.venv\Scripts\python.exe .\3_analytics\extract.py ".\3_analytics\samples\privacy_contract.pdf"
```

결과의 data.contract_review.items에서 상태·원문·페이지를 확인합니다.
규칙 밖 표현·표 레이아웃은 여전히 오판 가능성이 있어 사람이 원문을 확인해야 합니다.

## 급여명세서 항목 기재 점검 (1단계)

기존 facts와 contract_review는 유지하며 data.payslip_review에 결과를 추가했습니다.
다른 모듈·공통 모델·calc.py를 수정하지 않았습니다. 기재 유무 확인만 수행하고
위법 의심·법적 의무·수당 계산·공제 적정성은 판단하지 않습니다.
이 판단은 팀원의 법령 코드와 M1의 연결 단계에서 수행합니다.

공식 참고 자료는 reference/payslip_sources.json에 URL·확인일·안내 항목을 기록했습니다.
고용노동부 wageCal.do, 고객상담센터 FAQ 1000000947을 확인했고,
법령 담당자가 확인할 근로기준법 시행령 제27조의2 링크도 함께 기록했습니다.
M3의 sources는 법령 판단 결과를 생성하지 않으므로 비어 있습니다.

점검하는 6개 안내 영역 중 공제내역은 세부 항목과 총액을 나눠 7개 결과를 만듭니다.

- employee_identity: 마스킹된 근로자 식별정보의 기재.
- payment_date: 지급일. 귀속월을 지급일로 간주하지 않습니다.
- gross_pay: 공제 전 임금총액. 실지급액으로 대체하지 않습니다.
- wage_components: 발견된 항목별 금액. 전체 항목의 완전성을 보증하지 않습니다.
- calculation_method: 계산방법 기재. 실제 계산과 산식의 타당성 검사는 하지 않습니다.
- deduction_items / deduction_total: 공제 항목별 금액 / 총액을 각각 확인합니다.

계산방법·공제내역을 못 찾았을 때에는 적용 조건을 M3가 확정하지 않고
needs_review로 넘깁니다. 명시적인 빈칸은 blank, 판독 한계가 있으면 unreadable입니다.
같은 present/missing/blank/unreadable/needs_review 상태와 마스킹된 원문·쪽을 사용합니다.
식별정보는 raw_text에 [이름]/[사원번호]/[생년월일]로 표시하며 실제 값은 노출하지 않습니다.

로직은 document_check.py의 급여명세서 영역에 두고 같은 파일의 공통 모델·후보 추출·상태 문구를
재사용합니다. 급여명세서 규칙은 PAYSLIP_ITEMS에서 관리하며 새 의존성은 없습니다.

```powershell
.\3_analytics\.venv\Scripts\python.exe .\3_analytics\extract.py ".\3_analytics\samples\privacy_payslip.pdf"
```

data.payslip_review.items의 상태·evidence를 확인합니다.
현재 샘플에는 지급일과 수당 계산식·공제 세부항목이 없으므로 각각
missing / needs_review / needs_review가 나오는 것이 예상 결과입니다.
판정이 필요한 항목은 팀원의 법령 코드로 넘겨야 하며 M3가 위반으로 표시하지 않습니다.

## 단일 Agent 연결 흐름 (M1 담당자 전달용)

Agent는 M1에 하나만 둡니다. M3에는 별도 Agent나 M2 검색 코드가 없습니다.

1. M1이 file_id를 안전한 저장 경로로 변환하고 extract_document_facts를 호출합니다.
2. 개인정보 확인 후 facts와 contract_review/payslip_review의 마스킹된 근거를 읽습니다.
   present는 적법, missing/blank는 위법으로 변환하지 않습니다.
3. 사용자 질문·문서 사실·기준일을 토대로 M2 search_law_articles를 호출합니다.
   관련 조문·시행일·출처를 확인하고 문서의 field/page/raw_text와 연결합니다.
   M2의 질문 하이라이트 위치를 PDF 위치로 사용하지 않습니다.
4. 매칭된 법령의 적용 조건과 계산에 필요한 실제 사실을 확인합니다.
   OCR 수치·월 통상임금 여부·사업장 규모·근로시간 등이 미확인인 경우 추가 질문합니다.
   기본급을 월 통상임금으로 자동 대체하지 않습니다.
5. 합의된 계산 유형과 확인된 입력만 M3 calculate_labor에 전달합니다.
   facts.value는 문자열이므로 단위·수치를 검증한 뒤 계산용 숫자로 변환합니다.
   M2의 prepare_overtime_inputs가 제공되는 통합 버전에서는 그 검증 결과를 사용합니다.
   missing_inputs/unsupported가 있으면 임의 계산하지 않고 부족한 정보를 반환합니다.
6. M1이 문서 근거, 법령 근거, 산식·가정·결과를 합쳐 공통 API 응답으로 전달합니다.

calc.py는 아래 4개 공통 유형 안의 산식을 구현했습니다. 209시간을 자동 가정하지 않습니다.
법령이 매칭됐다는 이유만으로 계산 가능하다고 표시하지 않고 적용 확인·입력 검증을 거칩니다.
단일 Agent 호출 순서와 업로드·화면 연결은 M1 통합 작업이며 이번 M3 변경으로
앱 전체의 법령 매칭·계산 연결이 완료된 것은 아닙니다.

통합 요청 프롬프트:

> RULES.md와 공통 contracts.py를 읽고 M1의 기존 단일 Agent에만 연결해줘.
> M3 extract_document_facts의 facts와 review, M2의 실제 법령 검색 결과를 사용해
> 문서 근거와 법령을 매칭하고, 적용 조건과 계산 입력을 확인한 뒤 기존
> calculate_labor를 호출해줘. 확인되지 않은 값은 추가 질문으로 돌려줘.
> M3에 Agent·법령 코드·새 공통 모델을 복제하지 말고, 공통 계약 변경이 필요하면
> 영향 필드부터 설명해줘. 개인정보 확인 전 외부 전송을 막고 기존 응답 5개 키를 유지해줘.

## 계산 기능: calc.py

공통 `calculate_labor(calc_type, inputs)` 시그니처·응답 5개 키·CalcType 4종을 유지합니다.
다른 담당 폴더·공통 모델·requirements.txt는 수정하지 않았습니다.
기존처럼 기본급·연장시간 2개만 주면 계산하던 동작은 입력 부족 응답으로 바뀝니다.

| calc_type | inputs.mode | 산식과 범위 |
| --- | --- | --- |
| overtime | overtime (기본) | 통상시급 × 주간 비휴일 연장시간 × 1.5 |
| overtime | night | 통상시급 × 야간시간 × 0.5. 야간 가산분만 |
| overtime | holiday | 휴일 날짜별 8시간 이내 1.5, 초과 2배를 합산 |
| overtime | weekly_holiday | 확인된 주 40시간·5일 기준 주휴 비례식. 한 주 금액 |
| minwage | comparison (기본) | 적용 최저시급 × 적용기준시간, 산입임금과 산술 비교 |
| annual | unused (기본) | 확인된 지급대상 미사용 일수 × 1일 지급기준 임금 |
| injury | employer_compensation (기본) | (평균일급−해당일 기지급 임금) × 0.6 × 일수 |

공통 유형을 늘리지 않고 mode로 세부 산식을 구분합니다. 주휴도 기존 시간 관련 유형인
overtime 안의 별도 mode이며 연장근로로 간주한다는 뜻은 아닙니다.
주휴를 별도 CalcType으로 분리하는 API 변경은 M1과 합의할 후속 사항입니다.
야간·연장·휴일 결과를 합칠 때 기본 1.0을 중복 더하지 않아야 합니다.
휴일 결과에는 근로 대가가 포함되고 유급휴일 자체의 임금은 포함하지 않습니다.
최저임금은 공식 자료에서 기준일별 기본 시급을 선택하며 감액 조건·산입범위는 M1/M2가
확인해야 합니다. 연차 발생·소멸·사용촉진, 재해 인정·중복보상도 M1/M2가 확인합니다.
injury는 산재보험 휴업급여 70% 계산이 아닙니다.
퇴직금·세금·4대보험 공제·실수령액 자동 계산은 지원하지 않습니다.

### 입력과 팀원 연결

inputs의 공통 필수값은 reference_date, law_result, applicability_confirmed=true입니다.
law_result에는 M2 search_law_articles의 **실제 전체 응답**을 넣습니다.
data.reference_date가 계산 기준일과 일치하고 sources에 해당 법·조문·verified·시행일·공식 URL이 있어야 합니다.
M3가 직접 네트워크 조회하거나 출처의 verified를 만들어 넣지 않습니다.
확인 플래그는 사용자 자유 입력이 아니라 M1의 적용 검토 결과로 전달해야 합니다.

| 산식 | 주요 수치 입력 | 추가 확인 플래그 |
| --- | --- | --- |
| 시간 관련 공통 | ordinary_hourly_wage 또는 base_salary + ordinary_monthly_basis_hours | ordinary_wage_confirmed; 월급 환산 시 base_salary_is_monthly_ordinary_wage |
| 연장 | overtime_hours | article_56_applies, daytime_overtime_only |
| 야간 | night_hours | article_56_applies, night_hours_22_to_06_confirmed |
| 휴일 | holiday_daily_hours: 날짜별 순근로시간 배열 | article_56_applies, holiday_daily_hours_confirmed |
| 주휴 | weekly_scheduled_hours | weekly_holiday_eligible, weekly_holiday_not_already_included, standard_40h_5day_basis_confirmed |
| 최저임금 | included_wage, minimum_wage_basis_hours, minimum_hourly_wage, rate_year | minimum_wage_rate_confirmed, included_wage_scope_confirmed, minimum_wage_hours_confirmed, single_rate_period_confirmed |
| 연차 | unused_days, daily_leave_wage | unused_leave_payable_confirmed, daily_wage_basis_confirmed |
| 재해 휴업보상 | average_daily_wage, compensation_days, paid_daily_wage (없으면 0) | article_79_applies, average_wage_confirmed, no_duplicate_compensation_confirmed, compensation_days_confirmed |

최저임금의 minimum_hourly_wage와 rate_year를 생략하면 reference_date에 맞춰
reference/minimum_wage_rates.json에서 채웁니다. 값을 전달하면 공식 자료와 일치하는지 검사합니다.
2026년은 시간급 10320원, 2027-01-01부터는 10700원입니다. 월 209시간은
각각 2156880원·2236300원이지만 실제 입력 시간을 209로 강제하지 않습니다.
시급 인상으로 바뀐 것은 금액이며 '적용 시급 × 적용기준시간' 산식은 유지합니다.
minimum_wage_rate_confirmed 등 적용 확인은 여전히 필요합니다. 시급 자료가 없는 연도는
missing_input으로 중단하고 공식 자료 갱신을 요청합니다.
수습 감액은 자동 적용하지 않습니다. M1/M2가 조건을 확인한 경우에만
minimum_wage_reduction_factor=0.9와 minimum_wage_reduction_confirmed=true를 전달합니다.
입력 적용시급도 기본시급×확인된 감액계수와 일치해야 합니다.
data.minimum_wage_reference에서 연도·효력 기간·공식 기본시급·실제 적용시급·출처를 확인합니다.

```powershell
.\3_analytics\.venv\Scripts\python.exe -B .\3_analytics\calc.py minwage --inputs .\3_analytics\samples\minimum_wage_request.json
```

2027년 기본시급 10700원이 data.minimum_wage_reference에 표시되며,
실제 법령 응답·적용 확인이 빠져 있어 missing_input이 정상입니다.

시간 값은 휴게시간을 제외한 순근로시간이며 서로 다른 법령·시급이 적용되는 기간은
분리해 계산합니다. 휴일은 기간 총합 한 개가 아니라 날짜별 시간을 넣습니다.
재해 일별 기지급액이 다르면 같은 기지급액끼리 나눠 호출합니다.

document_result에는 M3 추출 응답 전체 또는 data를 넣을 수 있습니다.
confirmed_fact_fields에 원본 대조를 마친 fact.field 이름을 넣으면
monthly_salary(원/월) → base_salary, hourly_wage(원/시간) → ordinary_hourly_wage 후보로 연결합니다.
별도의 통상임금 확인 플래그도 필요합니다. 같은 field의 값이 상충하거나 단위가 맞지 않으면
자동 채택하지 않습니다. 월 기본급을 월 통상임금으로 간주하지 않습니다.
명시적으로 전달한 수치가 문서 후보보다 우선하므로 M1이 충돌을 해결한 값만 전달해야 합니다.
document_evidence에는 fact 이름·쪽·추출방식·검토 표시만 보존하고 개인정보 원문을 복제하지 않습니다.

선택 입력 actual_paid를 넣으면 actual_paid_same_scope_confirmed=true도 필요합니다.
같은 기간·수당 범위의 기지급액과 비교하여 difference와 shortfall_amount를 반환합니다.
부족액은 산술 차이이며 체불 확정이 아닙니다. 정산·공제·소멸시효 등은 별도 판단입니다.

성공 data: formula, rows, assumptions, law, expected_amount(원 단위 반올림),
exact_amount(반올림 전 Decimal 문자열), sources(응답 최상위), document_evidence.
입력 부족은 missing_input + missing_inputs + data.questions이며 예상 금액을 생성하지 않습니다.
형식 오류는 error, 전달된 제56조·제79조 적용/주휴 자격이 false면 empty입니다.

M2의 현재 prepare_overtime_inputs는 검토한 플래그를 버리고 m3_kwargs에
base_salary/overtime_hours만 남깁니다. 그대로 호출하면 이제 missing_input이 정상입니다.
M1은 검토된 플래그·기준시간·기준일·실제 law_result를 보존해 inputs에 합쳐야 합니다.
이 추가 입력은 dict 내부 확장이며 공통 시그니처 변경은 아닙니다. M1/M2 실제 API E2E는 별도 통합입니다.

### 바로 실행

```powershell
.\3_analytics\.venv\Scripts\python.exe .\3_analytics\calc.py annual --inputs .\3_analytics\samples\calculation_request.json
```

이 샘플에는 금액·일수·기준일만 있어 법령 결과와 적용 확인이 부족하다고 표시합니다.
실제 조회하지 않은 M2 응답을 verified로 꾸민 성공 샘플은 넣지 않았습니다.
7개 산식의 성공·오류·보완 경로는 테스트 대역으로 손계산과 대조합니다.

```powershell
.\3_analytics\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --basetemp=3_analytics/.venv/calc-tests 3_analytics/tests/test_calc.py
```

### 코드 읽는 순서

1. Request/Response: Pydantic으로 Tool 경계를 검증합니다.
2. _facts: 확인된 문서 수치만 후보로 연결합니다.
3. _plan: 유형별 필수 수치·확인 조건·산식을 정합니다.
4. _law: M2의 출처·기준일·해당 조문을 확인합니다.
5. _number: bool, 음수, NaN, 단위 문자열 등을 거부하고 Decimal로 변환합니다.
6. _calculate: 부족한 입력을 모아 질문으로 반환하거나 계산합니다.
7. _evaluate: 법령 검색 없이 산술만 수행합니다.
8. main: JSON 파일 입력을 받아 같은 공개 Tool을 실행합니다.

추가 기술은 Python 표준 라이브러리 Decimal/date/argparse와 기존 Pydantic입니다.
OpenAI·LangSmith 키는 이 로컬 계산과 대조 단계에 필요하지 않습니다.

## 샘플 계약서 → 계산까지 한 번에 확인

```powershell
.\3_analytics\.venv\Scripts\python.exe -B .\3_analytics\samples\run_contract_calculation.py
```

실제 samples/privacy_contract.pdf를 매번 다시 읽고 extract_document_facts의 결과를
calculate_labor에 전달합니다. 월급 2500000원은 PDF 2쪽의 monthly_salary fact에서
연결하며 inputs.base_salary를 직접 채워 우회하지 않습니다.

법령 응답·통상임금 여부·적용 조건은 **테스트 대역**입니다. M2 API를 호출하지 않고,
실제 법적 적용이나 M1/M2 전체 연동을 검증한 결과로 사용하지 않습니다.
모든 저장 파일 이름에 .demo가 있으며 법령 summary와 report에도 테스트임을 표시합니다.

| 경우 | 입력 차이 | 예상 결과 |
| --- | --- | --- |
| 정상 | PDF 월급 + 테스트용 209시간·연장 10시간·확인 조건 | success, expected_amount=179426 |
| 부족 | 같은 문서·법령 대역에서 월 기준시간·연장시간 제거 | missing_input, 금액 미생성 |

손계산은 2500000 ÷ 209 × 10 × 1.5를 최종 원 단위 반올림한 179426원입니다.
209시간과 연장 10시간은 계약서에서 추출한 값이 아니라 시연을 위한 보완값입니다.
confirmed_fact_fields와 통상임금 확인도 실제 판정이 아닌 테스트 가정입니다.

결과는 samples/results/contract_calculation 아래 저장됩니다.

- report.demo.json: 추출값·보완값·정상/부족 검증 요약.
- extraction.demo.json: 이번 실행의 마스킹된 실제 추출 결과.
- inputs_success.demo.json / inputs_missing.demo.json: 각각 calc.py에 전달한 입력.
- result_success.demo.json / result_missing.demo.json: 공통 응답 5개 키 그대로인 계산 결과.

아래처럼 calc.py 자체로 각 경우를 다시 실행할 수도 있습니다.

```powershell
.\3_analytics\.venv\Scripts\python.exe -B .\3_analytics\calc.py overtime --inputs .\3_analytics\samples\results\contract_calculation\inputs_success.demo.json
.\3_analytics\.venv\Scripts\python.exe -B .\3_analytics\calc.py overtime --inputs .\3_analytics\samples\results\contract_calculation\inputs_missing.demo.json
```

정상 결과는 status, data.expected_amount, data.document_evidence의 field/page를
확인합니다. 부족 결과는 status, missing_inputs, data.questions를 확인하고
data.expected_amount가 없는지 확인합니다. 정보 부족은 실행 오류가 아니므로 종료 코드는 0입니다.
시연 스크립트는 예상 금액·부족 항목이 다르면 종료 코드 1로 실패를 알립니다.
저장 데이터는 가상 샘플의 마스킹된 분석 결과이며 원본 개인정보를 출력하지 않습니다.

## 다양한 서식 대조와 RAG

공식 2025 HWP의 계약서 5종(무기·기간제·연소·건설일용·단시간)과 친권자 동의서를
reference에 원문·목록으로 준비했습니다. 동의서는 참고 첨부이며 자체 완성도 점검은 미구현입니다.
contract_review.template_profile / template_candidates를 확인하세요.
표현으로 후보를 고르며 template_selection_requires_confirmation은 항상 true입니다.
서식 이름이 없거나 여러 유형이면 임의 확정하지 않고 일반 항목만 점검합니다.
연소형은 증명서·동의서 기재, 단시간형은 일별 시간표·초과근로 가산율을 추가 점검합니다.
단시간 표의 셀 관계는 needs_review로 남깁니다. 서식이 다양해도 모든 레이아웃을 완전히 읽는다는 뜻은 아닙니다.

RAG 데이터는 reference/template_chunks.jsonl의 61개 서식·절 조각입니다.
template_search.py에 로컬 검색을 구현했습니다. 임베딩·벡터 DB·답변 생성은 없으며,
담당자의 M1 단일 Agent가 이 검색 결과와 M3 분석 결과를 함께 사용할 수 있습니다.
상세 흐름·메타데이터·팀원 전달 프롬프트는 [reference/README.md](reference/README.md)를 참고하세요.

## 표준서식 검색 도구: template_search.py

공개 함수: `search_standard_templates(query, template_id=None, limit=5)`.
Agent 생성·등록, 법령 매칭, 계산 유형 결정·계산 검증은 수행하지 않습니다.
M1/M2·공통 모델·requirements.txt는 수정하지 않았습니다.

```powershell
.\3_analytics\.venv\Scripts\python.exe -B .\3_analytics\template_search.py "근로일별 근무시간" --template-id part_time --limit 3
.\3_analytics\.venv\Scripts\python.exe -B .\3_analytics\template_search.py "급여 지급일과 지급 방법" --limit 5
.\3_analytics\.venv\Scripts\python.exe -B .\3_analytics\template_search.py "부모 동의서" --template-id guardian_consent
```

template_id: indefinite / fixed_term / minor / construction_daily / part_time / guardian_consent.
생략하면 전체 서식에서 검색합니다. limit는 1~10입니다. query는 최대 2000자이며
전체 계약서 원문 대신 마스킹된 항목명·짧은 검색어를 전달하는 것이 적합합니다.
Tool은 query를 결과나 로그에 복제하지 않고 네트워크로 전송하지 않습니다.

공통 응답 5개 키를 유지합니다.

- success: 관련 원문 조각 발견. data.matches에 목록 반환.
- empty: 관련 조각을 발견하지 못함. 문서 항목 누락 판정과는 다름.
- missing_input: 빈 검색어. missing_inputs=["query"].
- error: 잘못된 입력, 자료 손상·누락·해시 불일치.

각 match에는 원본 chunk_id, document_id, template_id, title, text,
source_url, publication_date, effective_date, paragraph_start/end, page,
reference_kind, legal_rule을 보존하며 score와 matched_terms를 추가합니다.
text는 생성 요약이 아닌 실제 원문입니다. HWP에는 쪽 좌표가 없어 page=null입니다.
data.references는 서식의 공식 출처입니다. 최상위 sources는 법령·판례 전용이라 비웁니다.
참고 서식을 LawRef로 꾸미거나 verified 법조문으로 반환하지 않습니다.

사용 기술은 기존 Pydantic과 Python 표준 라이브러리입니다.
_load_corpus는 원본·텍스트·JSONL 해시와 조각의 문단·출처를 확인합니다.
_compact/_grams는 한글 띄어쓰기 차이를 정규화하고 두 글자 단위로 나눕니다.
_rank는 글자 조각의 BM25 점수와 임금/급여, 휴게/쉬는 시간 등의 표현 확장을 조합합니다.
주제가 인식되면 그 주제가 원문에 있는 조각만 반환합니다.
임베딩 의미 검색이 아니므로 새로운 표현을 모두 이해하지는 못하고 검색 점수도 확률이 아닙니다.
자료가 61개여서 매 호출 검증·검색하며 별도 DB나 영구 인덱스는 만들지 않습니다.
search_standard_templates가 입력 검증·필터·공통 응답을 담당하고 main은 CLI 진입점입니다.

Agent 담당자는 기존 M1 agent/tools.py의 단일 로더 방식으로
3_analytics/template_search.py의 search_standard_templates를 등록하면 됩니다.
등록은 M1 담당 작업이며 이번 변경에는 포함하지 않았습니다. M3가 M1/M2를 역방향 import하지 않습니다.
Agent는 data.matches의 원문·출처·문단을 활용하고 법령 적용·계산 판단은 별도 수행합니다.
현재 기능은 RAG 중 검색 단계이며 생성 답변까지 구현된 전체 RAG 앱이 아닙니다.

```powershell
.\3_analytics\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --basetemp=3_analytics/.venv/search-tests 3_analytics/tests/test_template_search.py
```

## 테스트 실행

테스트·가상 개인정보·PDF fixture는 제품 코드와 분리했습니다.

```powershell
.\3_analytics\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --basetemp=3_analytics/.venv/test-tmp 3_analytics/tests
$env:RUN_OCR_INTEGRATION = "1"
.\3_analytics\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --basetemp=3_analytics/.venv/ocr-test-tmp 3_analytics/tests
Remove-Item Env:\RUN_OCR_INTEGRATION
```

사용 기술: Pydantic, pypdf, RapidOCR/ONNX Runtime, pypdfium2/Pillow, pytest.
공통 requirements에 이미 있는 의존성만 사용합니다. 테스트용 PDF 제작에는 Codex의
번들 ReportLab만 사용했으며 제품 실행에 ReportLab은 필요하지 않습니다.


## 배포 설정과 담당 경계


기본 API는 기존 extract_document_facts를 호출합니다. PDF 텍스트·RapidOCR·DOCX만 읽으며
Granite·Torch를 로딩하지 않습니다. 환경 변수 M3_OCR_BACKEND로 기본 Tool을 바꾸던 방식은
중단했습니다. 기본 분석의 data.precision_suggestion은 제안 정보이며 실행 요청이 아닙니다.

### M3에서 구현한 것

- analyze_document_precisely(file_id, file_path=None, pages=None, timeout_seconds=600) 독립 Tool.
- 기본 결과를 다시 읽어 보존하고 정밀 결과·차이를 별도로 반환.
- 정밀 분석은 기본 비활성화. 명시적 호출과 서버 기능 활성화가 모두 필요.
- PDF/이미지만 지원하며 기본 작업당 최대 3쪽. DOCX는 PDF/이미지 변환 요청.
- 별도 Python 자식 프로세스에서 모델 실행. 시간 초과 시 해당 프로세스 트리를 종료.
- 같은 잠금 경로를 쓰는 호스트에서 동시 작업 1개. 사용 중이면 busy 반환.
- 실패·시간 초과·설정 누락에도 basic_result 보존. 파일 변경 감지 시 비교 중단.
- 비교는 선택 페이지의 facts만 수행. 일치·값/단위 차이·한쪽만 발견·여러 값을 구분.
- selected_value는 항상 null. 법령 매칭·계산 입력 선택·정확성 승인 없음.

### 배포에서 M1/통합 담당자가 연결할 것

업로드·file_id/안전한 경로·권한·변경 불가한 원본 저장은 M1 책임입니다.
파일 경로·실행 Python 경로를 API 사용자가 지정하게 만들지 않습니다.
기본 결과는 먼저 화면에 표시하고 정밀 요청은 작업 대기열에 넣습니다.
작업 상태·취소·재시도·저장 기간·화면 반영은 M1 API와 M4의 작업입니다.
M3 Tool은 동기 함수이므로 FastAPI의 비동기 요청 처리 안에서 직접 오래 기다리게 하지 않습니다.
M1의 작업 워커가 이 함수를 호출하고 상태 조회로 결과를 전달하는 구성을 사용합니다.

FastAPI 공식 문서도 무거운 계산은 별도 작업 시스템을 고려하도록 설명합니다.
https://fastapi.tiangolo.com/tutorial/background-tasks/#caveat
다중 서버의 작업 대기열·분산 잠금은 이번에 구현하지 않았습니다.
파일 잠금은 같은 파일을 공유하는 프로세스만 조정하며 여러 컨테이너 전체를 조정하지 않습니다.
호스트/장치별 워커 수를 제한하고 다중 호스트 실행은 통합 담당자의 대기열에서 조정해야 합니다.
부모 워커 자체가 강제 종료될 때의 자식 정리·재시작은 운영 프로세스 관리자/컨테이너에서도 설정합니다.

### 환경 설정

| 변수 | 기본값 | 의미 |
| --- | --- | --- |
| M3_PRECISION_ENABLED | 0 | 1일 때만 정밀 Tool 실행 |
| M3_PRECISION_PYTHON | 로컬 .venv/granite-runtime의 Python, 없으면 현재 Python | 운영에서는 정밀 환경의 절대 경로 지정 |
| M3_GRANITE_MODEL_DIR | M3 .venv/granite-model | 준비된 로컬 모델 경로 |
| M3_GRANITE_DEVICE | cpu | cpu 또는 검증된 cuda |
| M3_PRECISION_WORK_DIR | M3 .venv/precision-work | 쓰기 가능한 작업 잠금 폴더 |
| M3_RAPIDOCR_MODEL_DIR | M3 .ocr_models | 기본 OCR 모델 경로 |

기본 서비스 이미지에는 공통 requirements만 설치할 수 있습니다. 선택 서비스/워커에는
requirements-granite.txt를 추가하고 모델을 배포 준비 단계에 내려받습니다.
Git에는 가중치를 넣지 않고 버전을 고정한 배포 산출물·모델 저장소/볼륨에서 공급합니다.
읽기 전용 배포 이미지에서는 모델을 미리 포함하고 작업 잠금 폴더는 쓰기 가능한 볼륨으로 지정합니다.
여러 ASGI 프로세스마다 모델을 로딩하면 메모리가 중복 사용될 수 있습니다.
https://fastapi.tiangolo.com/deployment/concepts/#memory-per-process

현재 Windows CPU 테스트는 모델 가중치 약 5.37GB, PNG 한 장 분석 약 4분,
최대 작업 메모리 약 11.2GiB였습니다. 작은 메모리의 기본 웹 서버에서 같은 모델을
함께 실행하는 구성은 적합하지 않을 수 있습니다. 실제 배포 장치에서 다시 측정해야 합니다.
Linux/CUDA 호환성·부하 시험·외부 대기열·운영 장애 복구는 아직 검증하지 않았습니다.
CPU는 요청마다 로딩 비용이 있으므로 대량 처리에서는 전용 모델 워커의 재사용을 검토합니다.

### 데이터 경계

정밀 결과는 원문 전사 보증이 아닙니다. 두 엔진이 일치해도 정확성·법적 적정성을 확정하지 않습니다.
only_basic/only_precision은 한쪽에서 발견했다는 뜻이며 문서에 내용이 없다는 뜻이 아닙니다.
DOCX 논리 블록을 PDF 쪽 번호로 전달하지 않습니다. 변환본은 새 file_id로 관리합니다.
M3 비교 결과를 기존 facts에 자동 병합하거나 계산 입력으로 자동 채택하지 않습니다.
개인정보는 양쪽 모두 기존 마스킹을 사용하며 외부 LLM 전송 전 수동 확인 경계도 유지합니다.

### 로컬 실행

기본 분석·제안만 확인:

```powershell
.\3_analytics\.venv\Scripts\python.exe -B .\3_analytics\precision.py .\3_analytics\samples\privacy_contract.png
```

정밀 실행·비교(현재 CPU에서는 수 분 소요):

```powershell
$env:M3_PRECISION_ENABLED = "1"
.\3_analytics\.venv\Scripts\python.exe -B .\3_analytics\precision.py .\3_analytics\samples\privacy_contract.png --run --pages 1 --timeout 600
Remove-Item Env:\M3_PRECISION_ENABLED
```

data.basic_result / precision_result / comparison을 따로 확인합니다.
--run 없이 실행하면 환경 변수 설정과 관계없이 기본 분석만 수행합니다.
extract.py --ocr-backend granite와 run_granite_local.py는 개발용 직접 실험 경로로,
운영 정밀 분석은 시간·페이지·동시 실행 제한이 있는 precision.py Tool에 연결합니다.
M1 Tool 등록 코드나 API 계약은 수정하지 않았습니다.

### Granite 2B·500M 동일 샘플 비교

기본 추출·정밀 Tool의 기본 모델은 변경하지 않습니다. 아래는 개발용 성능 비교입니다.
현재 로컬에는 2B(`.venv/granite-model`)와 500M(`.venv/granite-model-500m`)을 별도로 준비했습니다.
500M 공식 저장소는 https://huggingface.co/ibm-granite/granite-docling-v2-500m 이며,
비교 버전은 `5c755096c2bda47ca448794fb842f758dd959a58`입니다.
가중치·캐시는 Git 제외 대상인 `.venv` 안에만 저장합니다. 문서 외부 전송은 없습니다.

프로젝트 루트 PowerShell에서 두 모델을 다시 측정합니다(수 분 소요).

```powershell
.\3_analytics\.venv\granite-runtime\Scripts\python.exe -B .\3_analytics\samples\run_granite_local.py --compare --threads 4
```

동일한 `samples/privacy_contract.png` 한 장을 CPU float32·4스레드·전체 페이지
`<doclang>`·greedy 생성 조건으로 순차 실행합니다. 각 모델은 새 프로세스에서 로딩됩니다.
추론 시간은 기존 M3 추출·마스킹·항목 점검까지 포함하고, 모델 로딩은 별도 측정합니다.
최대 메모리는 Windows 프로세스의 PeakWorkingSetSize로 로딩과 추론 모두 포함합니다.
운영체제 파일 캐시는 비우지 않으며, 모델당 1회여서 통계적인 성능 보장은 아닙니다.
밀도 라우터 자동 선택·양자화·GPU 최적화는 이번 비교 범위에 포함하지 않습니다.

`samples/results/granite_comparison/comparison.json`에서 시간·메모리 비율을,
각 `2b/`, `500m/`의 `report.json`에서 개별 측정값과 패키지·가중치 버전을,
`png_analysis.json`에서 마스킹된 공통 Tool 응답을 확인합니다.
정확도는 월급 2500000원, 근무시간 09:00~18:00, 휴게시간 12:00~13:00의
3개 정답 항목이 중복·상충 없이 정확히 추출됐는지 평가합니다.
전체 글자 정확도나 다양한 실제 계약서의 정확도를 뜻하지 않습니다.
마스킹은 샘플의 알려진 가상 이름·주민번호·전화번호 잔존 여부를 검사하며,
모든 문서에서 개인정보가 완벽히 제거된다는 보장은 아닙니다.

2026-12-07 이 PC(i5-1340P, RAM 32GB, CPU 실행)의 1회 실측:

| 항목 | 2B | 500M |
| --- | --- | --- |
| 모델 로딩 | 14.50초 | 9.96초 |
| 분석·마스킹·항목 점검 | 244.28초 | 26.59초 |
| 로딩 포함 합계 | 258.78초 | 36.55초 |
| 최대 작업 메모리 | 11446.0MiB (11.18GiB) | 3430.4MiB (3.35GiB) |
| 정답 필드 일치 | 3/3 | 2/3 (휴게시간 미추출) |
| 문서 종류 | contract | unknown |
| 알려진 가상 개인정보 결과 잔존 | 없음 | 없음 |

이 샘플에서 500M은 분석 약 9.19배, 로딩 포함 약 7.08배 빨랐으며 최대 작업 메모리는 약 70% 적었습니다.
그러나 휴게시간과 문서 종류 인식에 실패해 500M을 기본 모델로 교체하지 않았습니다.
status=success는 실행 성공이며 정답 정확성을 뜻하지 않습니다. 500M의 passed=false는
측정 실패가 아니라 정답 필드 검사 미통과입니다. 이 수치를 다른 문서·서버에 일반화하지 않습니다.

### 표·현장어가 있는 복잡한 계약서 비교

`samples/complex_contract.pdf`는 병합 셀이 있는 임금표, 3열 근무조건 표,
현장어(본봉·잔업대·심야대·특근대·새참), 미적용 과거 금액과 별도 실비를 포함한
가상 1쪽 문서입니다. 실제 개인정보는 없으며 실제 계약용 서식이 아닙니다.
동일 PDF를 144dpi로 렌더링한 `complex_contract.png`로 이미지 전용
`complex_contract_scanned.pdf`를 만들어 시각적 내용을 동일하게 유지했습니다.
스캔본에는 텍스트 레이어가 없음을 검사했습니다. 흐림·회전·필기까지 검증한 샘플은 아닙니다.

현재 준비된 로컬 환경에서 다음 명령으로 4개 경로를 순차 비교합니다.

```powershell
.\3_analytics\.venv\Scripts\python.exe -B .\3_analytics\samples\complex_contract_benchmark.py --run
```

순서: 기본 텍스트 PDF 추출 → 기본 스캔 PDF OCR → 스캔 PDF Granite 500M → Granite 2B.
각 경로는 독립 프로세스로 실행하며 최대 30분 제한이 있습니다.
기본 OCR은 기존 200dpi·2스레드, Granite는 기존 144dpi·CPU float32·4스레드 설정을 유지합니다.
최초 저장된 비교 결과는 현장어 매핑 추가 전 기준입니다. 재실행은 현재 extract.py 규칙을 사용합니다.
Granite 모델 로딩은 별도 표시하고 OCR 초기화는 처리 시간에 포함합니다.
사용자 대기 시간을 비교할 때는 `total_seconds`를 확인합니다. 전체 Python 시작 시간은 포함하지 않습니다.
가중치와 생성용 패키지 설치는 측정 시간에 포함하지 않습니다.

`samples/results/complex_contract/report.md`에 읽기 쉬운 비교표,
`comparison.json`에 전체 측정값, 엔진별 하위 폴더에 다음 결과를 저장합니다.

- `analysis.json`: 기존 공통 응답 형식의 실제 결과
- `masked_text.txt`: 기존 마스킹을 거친 판독 텍스트
- `report.json`: 속도·메모리·8개 항목의 정답/미추출/상충 평가

정답은 `samples/complex_contract_expected.json`으로 사전 고정하고 모델에 제공하지 않았습니다.
8개 중 3개는 기존 표준 라벨, 5개는 이 문맥에서 정한 현장어 대응입니다.
모든 엔진에 동일한 facts 규칙을 적용합니다. 현장어 연결 개선 전후는 아래 명령으로 따로 비교합니다.
‘라벨과 값이 텍스트에 있음’은 셀 대응이나 의미 이해를 보장하지 않습니다.
추가 텍스트 오류율은 작성 PDF의 텍스트 순서와 비교한 정규화 편집거리입니다.
공백·문장부호를 제외하며 셀 순서 차이도 오류로 셉니다. 직접 추출의 0%는 비교 기준 자체입니다.
문서 종류 인식은 별도 기록합니다. 법적 판단·수당 계산은 이 실험에 포함하지 않습니다.

저장된 결과의 비교표만 다시 생성하려면 `--summarize`를 사용합니다.
샘플 재생성의 `--prepare`는 ReportLab이 설치된 Python과 Windows 맑은 고딕 폰트가 필요하며,
제공된 PDF로 비교할 때는 ReportLab이 필요하지 않습니다. 공통 requirements는 수정하지 않았습니다.

### 현장어·동의어 연결 (기존 파일에 통합)

`extract.py`의 `ALIASES`에서 기존 표준 field에 연결할 라벨을 관리합니다.
ZIP의 라벨별 표현 목록·근접 값 탐색 구조를 참고했고 외부 프로젝트의 의료·화학물질 판단 로직은 가져오지 않았습니다.
본봉→base_salary, 월 보수→monthly_salary, 시간당 임금→hourly_wage,
잔업대/잔업수당→overtime_pay, 심야대/심야수당→night_pay,
특근대/특근수당→holiday_pay 후보, 새참/쉬는 시간→break_time 후보를 지원합니다.
문자 유사도만으로 알 수 없는 표현을 추정하거나 법적 수당 성격을 확정하지 않습니다.

별칭의 값은 기존 facts 키를 유지하며 모두 `needs_review=true`입니다.
`raw_text`는 라벨을 표준어로 바꾸지 않은 마스킹된 실제 판독 내용입니다.
`warnings`에서 어떤 표현을 어느 field 후보로 연결했는지와 확인 사유를 확인합니다.
특근은 연장·휴일 작업 중 어느 의미인지, 새참은 자유로운 휴게시간인지 확인해야 합니다.
이 단계는 문서 정보 후보 추출이며 법적 판단·자동 계산 입력 선택이 아닙니다.
계산 Tool의 기존 `confirmed_fact_fields` 확인 절차도 유지합니다.

같은 페이지·field·단위·값이 같으면 별칭 때문에 facts를 중복 추가하지 않습니다.
값이 다르면 기존 값을 덮어쓰지 않고 모두 보존하며 관련 값에 확인 필요를 표시합니다.
금액의 미적용·과거·폐기·예시 문맥은 표준 라벨과 별칭에 같은 규칙을 적용합니다.
미지급·미정산 금액은 과거 문맥이 있어도 확인 필요 후보로 보존합니다.
금액의 천 단위 쉼표와 만원 단위는 기존 MONEY/_value 처리를 재사용합니다.
문서에 없는 값을 추정하지 않으며, 다른 항목명을 건너뛰어 다음 숫자를 가져오지 않습니다.
표의 공간상 셀 대응·복잡한 문맥 해석은 이번 기능에 포함하지 않습니다.

기존 복잡한 샘플 결과 파일을 사용해 개선 전후를 비교합니다. 새 파일은 만들지 않고
기존 `comparison.json`의 `alias_improvement`와 기존 `report.md`의 개선 전후 표를 갱신합니다.

```powershell
.\3_analytics\.venv\Scripts\python.exe -B .\3_analytics\samples\complex_contract_benchmark.py --compare-aliases
```

같은 판독 텍스트에서 별칭 없음/있음을 비교하고, PDF 직접 추출과 스캔 OCR의 공개 Tool도 실제로 실행합니다.
Granite는 저장된 텍스트의 후처리 비교이며 모델을 다시 실행하지 않습니다.
샘플의 네 경로 모두 3/8→8/8개(확인 필요 후보 포함)였습니다. 확정 정확도·법적 판단 성공률이 아닙니다.
동일 텍스트에서 facts 처리 100회 평균을 비교했으며 추가 비용은 약 0.1ms 수준이었습니다.
실제 PDF/OCR 재실행 결과는 `alias_improvement.cases.pdf_text/pdf_ocr.live_result`에서 확인합니다.
기존 전체 엔진 비교·PDF·판독 텍스트는 유지합니다. API 키나 새 패키지는 필요하지 않습니다.

### OCR 표의 좌표·인식 점수 연결

기존 `document_readers.py`에서 RapidOCR 결과의 텍스트·4꼭짓점 좌표·인식 점수를 한 번의
OCR 호출로 받습니다. 공개 읽기 함수는 문자열과 호환되는 반환값을 유지합니다.
추출 요청 내부에서만 원문 토큰을 전달하고, 최종 응답의 `source_locations[].ocr_tokens`에는
`id/box/confidence`만 남깁니다. 토큰 원문·이름·주소를 위치 정보에 복제하지 않습니다.

`extract.py`는 금액 항목명과 오른쪽 금액의 세로 겹침(짧은 박스 높이의 50% 이상)을 확인합니다.
같은 행에 여러 금액이 있으면 명확한 금액 머리글 열에 해당하는 하나만 연결 후보로 좁힙니다.
여전히 여러 후보이면 `table_links[].candidates`에 남기고 좌표 기반 값은 자동 선택하지 않습니다.
항목명과 금액 사이에 다른 항목명이 있으면 역시 자동 연결하지 않습니다.
인식 점수가 없거나 0.85 미만, 동의어 의미가 애매함, 기존 텍스트 값과 충돌하는 경우
`status=needs_review`와 `reasons`를 남깁니다. 0.85는 보수적으로 정한 확인 기준이며 보정된 정확도 확률이 아닙니다.

최종 Tool의 5개 키와 facts 필드는 유지합니다. 위치 근거는 기존 `source_locations` 안에 기록합니다.

- `coordinate_basis`: `rendered_image_pixels_top_left` (렌더링/회전 보정/축소 후 이미지의 왼쪽 위 기준 픽셀)
- `image_size`: 해당 이미지 폭·높이. PDF의 point 좌표나 원본 사진의 EXIF 보정 전 좌표와 다릅니다.
- `ocr_tokens`: 토큰 번호·4꼭짓점 좌표·OCR 인식 점수. 원문 텍스트 없음.
- `table_links`: field·항목 토큰 번호·금액 후보·연결한 금액 토큰 번호·확인 사유.

`linked`는 좌표상 연결 후보가 하나라는 뜻입니다. OCR facts는 여전히 `needs_review=true`이며
법적 성격이나 계산 입력이 확정됐다는 뜻이 아닙니다. `needs_review`는 해석·점수·연결 확인 필요,
`excluded`는 미적용·과거·예시 문맥으로 해당 좌표 연결을 제외했다는 뜻입니다.
다른 유효 금액을 발견하면 기존 텍스트 후보와 함께 보존하고 경고합니다.
명시적인 미적용 금액으로 확인한 경우에는 텍스트·좌표 경로 모두 facts에서 제외합니다.
따라서 모호한 좌표 연결에 선택값이 없어도 이전 텍스트 후보가 facts에 있을 수 있습니다.
계산의 기존 confirmed_fact_fields 확인 절차는 유지합니다.

현재는 별도 OCR 박스로 인식된 같은 행의 금액 연결을 지원합니다. 셀 경계선 검출,
회전된 표·복잡한 여러 줄/병합 셀의 완전한 복원, 숫자와 '원'이 서로 다른 박스인 경우의 병합은 지원하지 않습니다.
좌표나 점수가 없는 OCR 결과·텍스트 PDF·DOCX·Granite의 기존 경로도 유지합니다.

복잡한 샘플의 실제 OCR 결과를 한 번 얻고, 같은 텍스트에서 좌표 연결 유무를 비교합니다.
새 결과 파일 대신 기존 comparison.json의 `spatial_improvement`와 report.md의 표를 갱신합니다.

```powershell
.\3_analytics\.venv\Scripts\python.exe -B .\3_analytics\samples\complex_contract_benchmark.py --compare-spatial
```

샘플은 8/8→8/8개(후보 포함)로 유지됐고, 금액 5개에 좌표 근거가 추가됐습니다.
본봉·월급 2개는 위치상 단일 연결, 잔업대·심야대·특근대 3개는 의미 확인 필요였습니다.
정확도 상승을 증명하는 수치는 아니며, 다중 후보·점수 누락·낮은 점수·다른 행·기존 값 충돌은 별도 테스트로 검증합니다.
실제 처리 시간과 동일 OCR 결과의 후처리 20회 평균은 보고서에 기록합니다.

### OCR 좌표 경로의 마스킹 재노출 방지

좌표 연결 전에 기존 NAME/SENSITIVE/식별번호 규칙을 OCR 토큰에도 적용합니다.
문서 전체·페이지별 토큰 문맥에서 마스킹 범위와 겹치는 토큰은 연결용 텍스트를 비워
금액 후보, facts.raw_text, table_links.candidates/value로 재노출되지 않게 합니다.
여러 토큰으로 분리된 식별번호와 다른 페이지에서 발견한 이름도 검사합니다.
동일 문자열이 개인정보 문맥에도 등장하면 보수적으로 해당 토큰을 제외할 수 있습니다.
제외 사실은 개인정보 값 없이 warnings에 표시하고 위치에는 기존 좌표·인식 점수만 남깁니다.
입력 토큰 객체는 변경하지 않으며, 정상 금액·페이지·좌표·공통 응답 필드는 유지합니다.

이 수정은 기존 마스킹 대상의 OCR 좌표 경로 재노출을 막는 범위입니다.
라벨 없는 이름 등 기존 마스킹 규칙의 미탐지 문제를 모두 해결한 것은 아닙니다.
masked=true와 privacy_review_required=true의 의미 및 외부 전송 전 확인 경계는 유지합니다.

### 복합 이름 라벨 마스킹

`extract.py`의 NAME_LABEL은 '근로자 성명', '대표자 성명', '직원 이름', '사용자 성명' 같은
긴 라벨을 짧은 라벨보다 먼저 인식합니다. 라벨 내 공백·줄바꿈과 (갑)/(을) 표기를 처리하며,
기존 '성명/직원명/이름/대표자/근로자' 형식도 유지합니다.
이름 후보 수집을 `_name_candidates`에서 재사용하여 텍스트 마스킹과 OCR 좌표 보호에 같은 기준을 적용합니다.
라벨 단어 자체는 이름으로 등록하지 않고, 미작성 이름 다음의 '기본급: 금액' 같은 기재도 이름 후보에서 제외합니다.
확인된 이름은 같은 문서의 다른 페이지·DOCX 블록에서도 가립니다.
공통 응답·facts·CLI·정상 금액 및 시간 추출·privacy_review_required 표시를 유지합니다.
한글 및 기존 패턴에 맞는 영문 이름을 대상으로 하며, 라벨 없는 이름·모든 언어의 이름 탐지를 보장하지 않습니다.

### 미적용·과거 금액과 미지급 금액 구분

`extract.py`의 `_amount_context`와 `_amount_state`를 표준 라벨·동의어·OCR 좌표 연결에서 재사용합니다.
대상 금액의 행·절과 인접 항목을 구분해, 같은 문서의 다른 현재 금액까지 제외하지 않도록 합니다.

- 미적용·종전·과거·변경 전·폐기·예시·참고용으로 명시된 금액은 facts에서 제외하고 사유만 warnings에 남깁니다.
- 미지급·미정산·체불 표현이 있으면 과거 문맥이 함께 있어도 금액을 보존하고 needs_review=true로 표시합니다.
- '미적용 아님', 적용 여부 확인 필요, 기존·이전 금액처럼 해석이 불명확한 경우도 확인 필요 후보로 보존합니다.
- 같은 페이지에서 과거 금액과 현재 금액이 함께 나오면 각각의 인접 문맥을 검사합니다.
- OCR에서 제외된 금액이 좌표 경로로 다시 추가되지 않게 페이지 텍스트의 상태도 함께 확인합니다.
  같은 금액에 여러 적용 문맥이 있거나 텍스트와 좌표 문맥이 다르면 자동 제외·선택 대신 확인 필요로 남깁니다.

예: '종전 기본급 240만원 / 현재 본봉 250만원'은 현재 250만원 후보만,
'종전 미지급 기본급 240만원'은 확인 필요 240만원 후보를 반환합니다.
여기서 '미지급'은 문서에 적힌 표현이며 실제 체불·지급 의무를 판정한 결과가 아닙니다.
제외된 금액의 좌표 후보는 table_links의 excluded 상태로 추적할 수 있지만 일반 facts로 사용하지 않습니다.
모든 금액이 제외되면 기존 empty 상태를 사용합니다. 공통 5개 키·공개 함수·CLI·의존성은 유지합니다.
복잡한 자연어의 적용 범위를 모두 이해하는 기능은 아니므로 원문 및 확인 필요 사유를 대조해야 합니다.

### 같은 항목의 서로 다른 금액

`extract.py`의 `_mark_amount_conflicts`가 표준 라벨·동의어·OCR 좌표 연결을 마친 금액 후보를
field별로 확인합니다. 페이지나 DOCX 블록이 달라도 같은 항목에 서로 다른 금액·단위가 있으면
해당 항목의 모든 facts에 needs_review=true를 표시하고 warnings에 확인 사유를 한 번 남깁니다.
기간별 정상적인 금액 차이일 수도 있으므로 오류·위법으로 단정하지 않습니다.

원래 값·단위·raw_text·페이지·추출 방법·목록 순서를 보존하며 최신값·최대값·첫 값을 자동 선택하지 않습니다.
Decimal 비교로 '250만원'과 '2,500,000.00원'을 같은 금액으로 봅니다. 비교를 위한 정규화가 원래 값을 바꾸지는 않습니다.
기본급과 월급처럼 field가 다르면 서로 상충한다고 묶지 않습니다.
명시적 미적용·과거 금액을 제외한 뒤 최종 후보를 검사하며, 기존 OCR·동의어의 확인 필요 표시도 유지합니다.
새 응답 키·의존성·공개 함수는 추가하지 않았습니다. 기존 공통 5개 키와 facts 형식을 사용합니다.
계산은 기존 절차대로 확인된 값이 필요하며, confirmed_fact_fields에 항목명을 넣었더라도 서로 다른 금액을 자동 채택하지 않습니다.

### 일반 근로시간과 별도 시간 항목의 구분

`extract.py`의 RULES.work_hours는 소정근로시간·근로시간·근무시간·출퇴근시간을 읽습니다.
소정근로시간은 짧은 근로시간 라벨보다 먼저 인식해 raw_text에 전체 라벨을 보존합니다.
`_general_work_hours_label`은 바로 앞의 연장·야간·휴일·초과·잔업·특근 수식어를 확인하여
이런 별도 항목을 일반 work_hours로 잘못 추출하지 않게 합니다.
붙임·공백·줄바꿈과 괄호/표 구분자로 분리된 수식어도 확인하며, 제외 사유는 warnings에 남깁니다.
같은 문서에 정상 근로시간과 연장근로시간이 있으면 정상 근로시간만 work_hours로 반환합니다.
휴게시간·임금·페이지 정보·마스킹·OCR 확인 필요 표시·공통 응답은 유지합니다.
연장·야간·휴일 시간의 새 fact를 추정하거나 이를 계산 입력으로 자동 변환하지 않습니다.
별도 시간만 있고 다른 지원 사실이 없으면 기존 empty 상태를 사용합니다.
이 규칙은 라벨의 명시적인 수식어 구분이며, 복잡한 자연어에서 근로시간의 법적 성격을 판단하지 않습니다.

### 서식 점검 실패 시 facts 보존

`extract.py`는 읽기·마스킹·사실 추출 이후의 계약서 점검, 급여명세서 점검,
정밀 분석 제안을 각각 분리해 실행합니다. 자료 누락·해시 불일치·손상 JSON·점검 응답 형식 오류가
발생해도 이미 추출한 facts·페이지·위치·마스킹 표시와 성공한 다른 점검 결과를 보존합니다.
점검 모듈 자체를 불러오지 못한 경우에도 추출 결과는 유지합니다.

부분 실패는 최상위 status=error, 일반화된 error, missing_inputs, data.warnings로 표시합니다.
실패한 review는 applied=false, document_status=unreadable, items=[]와 자료 점검 실패 사유를 반환합니다.
여기서 unreadable은 해당 점검을 완료하지 못했다는 뜻이며 원본 문서를 못 읽었다는 뜻으로 단정하면 안 됩니다.
점검 실패를 항목 누락·법적 위반으로 바꾸거나, 실패한 점검의 항목을 정상 결과처럼 생성하지 않습니다.
원문·경로가 포함될 수 있는 예외 메시지를 출력하지 않고 점검 종류와 예외 타입만 로그에 남깁니다.
마스킹 실패나 읽기·추출 자체의 예외를 무조건 성공으로 바꾸는 기능은 아닙니다.
전체 점검에 실패하고 facts가 없어도 empty로 숨기지 않고 error를 유지합니다.
계산 Tool의 기존 '성공한 문서 응답만 입력 후보로 사용' 경계도 변경하지 않았습니다.

### 기본 분석 시간 제한·동시 실행 제한

`extract_document_facts`와 기본 `extract.py` CLI는 별도 Python 프로세스에서 분석합니다.
PDF·OCR뿐 아니라 같은 기본 Tool로 읽는 이미지·DOCX에도 실행 제한을 적용합니다.
공개 함수 인자·기존 실행 명령·공통 응답 5개 키·의존성 버전은 유지합니다.

| 환경 변수 | 기본값 | 의미 |
| --- | --- | --- |
| M3_BASIC_TIMEOUT_SECONDS | 120 | 프로세스 시작부터 완료까지 제한 초, 정수 1~1800 |
| M3_BASIC_MAX_CONCURRENT | 2 | 같은 기본 작업 경로의 동시 실행 수, 정수 1~8 |
| M3_BASIC_WORK_DIR | 3_analytics/.venv/basic-work | 슬롯 잠금 파일을 두는 쓰기 가능한 경로 |

```powershell
$env:M3_BASIC_TIMEOUT_SECONDS = "120"
$env:M3_BASIC_MAX_CONCURRENT = "2"
.\3_analytics\.venv\Scripts\python.exe -B .\3_analytics\extract.py .\3_analytics\samples\privacy_contract.pdf
```

PDF는 각 페이지 처리가 끝날 때 마스킹·사실 추출·서식 점검을 거친 중간 응답을
프로세스 간 파이프로 전달합니다. 원문이나 OCR 토큰 텍스트를 체크포인트 파일에 저장하지 않습니다.
시간 초과 시 실행 중인 자식 프로세스 트리를 종료하고, 마지막 완결된 중간 응답의
facts·실제 쪽 번호·OCR 위치 정보를 보존하여 status=error로 반환합니다.
error·missing_inputs·data.warnings에 중단 사유를 표시하고, 미완료 페이지를 누락으로 확정하지 않습니다.
페이지 내부에서 아직 처리 중이던 내용은 복구하지 않으며, 완료된 체크포인트가 없으면 data={}입니다.
이미지·DOCX는 현재 전체 읽기 단위이므로 완료 전 중단 시 페이지별 중간 결과가 없습니다.

슬롯이 모두 사용 중이면 작업을 새로 시작하지 않고 error와 재시도 안내를 반환합니다.
자식 작업 종료·정리 후 슬롯을 반환하며, 종료 정리에는 제한 시간 외에 추가 시간이 들 수 있습니다.
OS 파일 잠금은 같은 호스트·동일 작업 경로를 사용하는 프로세스 사이에서 공유됩니다.
모든 API 워커가 동일한 슬롯 수와 작업 경로를 사용해야 합니다. 여러 서버·컨테이너 전체의
작업 수 제한이나 대기열은 배포 담당자가 별도로 구성해야 합니다.
읽기 전용 배포 환경에서는 M3_BASIC_WORK_DIR과 OCR 모델 캐시 경로를 쓰기 가능한 위치로 설정합니다.
API·프록시·화면 요청 시간 제한도 함께 맞춰야 하며, 오래 걸리는 요청에는 작업 상태 조회 방식을 권장합니다.

요청별 프로세스 격리로 시작 비용과 OCR 모델 재로딩 비용이 추가됩니다.
기본 분석에서 Granite 모델은 실행하지 않으며, Granite 정밀 분석의 기존 제한·잠금은 별도로 유지합니다.
개발용 `--ocr-backend granite` 직접 실험 경로에는 이 기본 실행 제한을 적용하지 않습니다.
테스트는 읽기 규칙 단위 검사와 실제 프로세스의 시간 초과·종료·교차 프로세스 잠금을 구분해 검증합니다.

### 일부 텍스트가 있는 스캔 PDF의 OCR 확인

비어 있지 않은 PDF 페이지는 기존 텍스트 추출을 유지합니다. 공백 제외 80자 이하이거나
대체 문자(�)가 3개 이상인 페이지에 가로·세로 각각 400픽셀 이상, 총 25만 화소 이상의
이미지가 있으면 OCR 확인 후보로 표시합니다. 일반 이미지와 Form 안의 이미지 자원을
최대 4단계까지 확인하며, 이미지 디코딩·OCR·Granite 추론을 자동 실행하지 않습니다.
짧은 텍스트만 있는 페이지나 작은 로고만 있는 페이지는 이 사유로 표시하지 않습니다.
이미지 자원 확인 자체가 실패하면 기존 텍스트를 보존하고 수동 확인 대상으로 표시합니다.

기존 facts의 값·근거·쪽 번호·text 추출 방식을 유지하고 해당 쪽의 needs_review를 true로 표시합니다.
source_locations[].ocr_review, missing_inputs, precision_suggestion의 partial_text_ocr_review와
target_pages에서 확인할 쪽을 찾을 수 있습니다. 공통 5개 키와 공개 함수·CLI는 유지합니다.
이 제안만으로 status를 error로 변경하지 않으며, facts가 없으면 empty일 수 있으므로
Agent·화면은 success뿐 아니라 empty 응답의 확인 항목과 정밀 분석 제안도 확인해야 합니다.
판별 기준은 휴리스틱이며 모든 혼합 PDF의 미인식 내용을 찾아낸다는 의미는 아닙니다.
확인 후 기존 정밀 분석 도구로 비교할 수 있고, 기본 결과는 자동 교체하지 않습니다.

### LangChain 지원 종료 경고 처리

PyPDFLoader import에서 발생하던 langchain-community의 DeprecationWarning을 확인했습니다.
경고 필터로 숨기지 않고, 기존 로더 내부와 동일한 pypdf의 plain 텍스트 추출을 직접 사용하도록 변경했습니다.
페이지 단위 추출, 빈 페이지 RapidOCR, 1부터 시작하는 쪽 번호, OCR 좌표 전달과 파일 닫기 처리를 유지합니다.
기본 PDF 경로는 LangChain·Torch·Granite를 import하지 않습니다.
이미 설치되어 있는 pypdf를 사용하므로 패키지 추가·업그레이드는 하지 않았습니다.
팀 공통 설치 명세와의 관계를 유지하기 위해 기존 requirements의 LangChain 항목도 이번에 삭제하지 않았습니다.
### 고훼손 PDF·이미지의 선택적 OpenAI 이미지 보완

`analyze_document_images_with_openai`는 기본 분석을 유지하면서 검토한 마스킹 PNG만 Responses API에 전송합니다. 훼손 단계는 실제 문서에서 자동 판별하지 않으므로, 누락이 있는 문서를 선택하여 명시적으로 실행합니다. `.env`의 기존 OpenAI 키·모델을 사용합니다.

1. 개인정보 영역을 직접 확인하고 쪽별 좌표 JSON을 작성합니다. 좌표는 `[왼쪽, 위, 오른쪽, 아래]`, 범위는 0~1입니다. 예: `{"1":[[0,0,1,0.25],[0.4,0.88,1,1]]}`. 예시 좌표를 실제 문서에 그대로 적용하지 마세요.
2. `python precision.py 문서.pdf --prepare-images 검토폴더 --redactions 좌표.json`으로 로컬 마스킹 초안을 만듭니다. 전송은 없습니다. 생성된 모든 PNG에서 개인정보가 제거됐는지 확인합니다. 최대 3쪽을 지원합니다.
3. `python precision.py 문서.pdf --openai-images 검토폴더/review.json --privacy-reviewed --timeout 120`으로 실행합니다. 기본값은 `3_analytics/.env`이고 `--env-file`로 바꿀 수 있습니다.

이미지·원본 해시, 마스킹 영역의 검은색 픽셀, 쪽·경로·크기를 검증합니다. 승인 PNG에서만 전체 페이지와 겹치는 확대 뷰를 만들고 메타데이터를 제거합니다. 원본 PDF나 원시 OCR 텍스트는 이미지 요청에 포함하지 않습니다. 단, 지정 영역 밖의 개인정보까지 자동으로 탐지·제거했다는 보장은 없으므로 이미지 검토가 필수입니다. 자동 재시도는 하지 않습니다.

응답의 `basic_result`는 보존하고 `api_result`와 `supplemented_details`에 후보를 제공합니다. 충돌 금액·날짜는 두 후보를 유지하며 `conflicts`에 수동 확인을 표시합니다. 모든 API 후보는 `needs_review=true`입니다. 이미지 근거 문구는 모델 자신의 전사 결과이며, 픽셀과 일치함을 독립적으로 검증한 값이 아닙니다. 숫자 토큰·날짜·좌표 검사는 있지만 환각을 완전히 차단하지 못합니다. 외부 API 비용·응답 시간은 `usage`와 모델에 따라 달라집니다. 호출 실패 시에도 기본 결과를 보존합니다.

이미지 경로는 `M3_OPENAI_VISION_MODEL`로 별도 모델을 지정할 수 있으며 기본값은 `gpt-4.1-mini`입니다. 같은 이름의 환경변수가 `.env`보다 우선합니다. 기존 `M3_OPENAI_MODEL`은 텍스트 API 경로에 계속 적용합니다. 실제 `.env`와 API 키는 코드 변경 과정에서 수정하지 않습니다.
# 엑셀 근무표·한글 문서 지원

`roster_readers.py`가 XLSX·표가 있는 PDF·HWPX·일반 HWP 5·PNG/JPG/JPEG를
동일한 행·셀 구조로 읽습니다. PDF는 실제 쪽 번호, 한글은 기존 미리보기의 블록 번호를 근거로 연결합니다.
이미지·스캔 PDF는 기존 RapidOCR 모델과 OpenCV로 선이 있는 표의 셀을 복원하며 외부 모델을 호출하지 않습니다.
OCR 결과는 ‘판독 확인’ 답변 전까지 총액을 표시하지 않습니다. 잘못 읽힌 값은 원본을 수정·재업로드합니다.
모델이 없으면 자동 다운로드하지 않으며, 흐린 사진·선 없는 표·복잡한 병합·중첩 표에서는 계산을 보류합니다.
PDF·이미지에서도 대상 선택 실패나 판독 실패 시 일반 LLM 경로로 원문 질문을 넘기지 않습니다.

`roster_conversation.py`는 질문의 이름으로 대상을 서버 내부에서 선택하고,
문서에 명시된 통상시급·근무기록·조건을 읽어 `roster_payroll.py`에 전달합니다.
시급 충돌·가산 적용·휴일 날짜·주휴/유급휴일 포함 범위가 불명확하면 기존 추가 질문으로 확인합니다.
예: `시급 12,000원`, `주휴는 각 주 8시간씩, 유급휴일은 총 8시간`, `주휴·유급휴일은 제외`.
별도 프론트엔드 설정창은 사용하지 않습니다. 임금은 Decimal로 계산하며 LLM은 호출하지 않습니다.
M1 세션에는 원문 질문·이름 대신 파일 해시, 토큰에 종속된 직원 식별값, 확인 조건만 보관합니다.
파일이 바뀌면 기존 답변을 재사용하지 않습니다. 결과는 기존 분석 화면에 표시합니다.

`office_readers.py`는 XLSX, HWPX와 일반 HWP 5 본문을 로컬에서 읽습니다.
XLSX/HWPX에는 추가 패키지가 필요하지 않습니다. HWP는 `requirements-office.txt`의
`olefile==0.47`이 필요하며 루트 requirements에서도 참조합니다. 구형 XLS는 XLSX로 저장합니다.
암호·배포용·보호·특수 HWP는 HWPX/PDF로 변환합니다. 그림·도형·인쇄 배치의 완전한 복원은 지원하지 않습니다.
수식·매크로·외부 링크를 실행하지 않습니다. 근무표의 수식 셀은 값으로 변환 후 업로드해야 합니다.

## 개인별 조건부 임금 계산

M1용 공통 계산 진입점은 `work_pay_tool.calculate_work_pay()`입니다.
사람(실명 또는 익명 ID)·시작일/종료일·계산 항목·확인 조건을 명시적으로 받고
기본분 포함/가산분 여부를 구분해 반환합니다. 호출 예제·항목 ID·조건·연결 책임은
[공통 계산 도구 연동 안내](WORK_PAY_TOOL.md)를 참고하세요. 1번 폴더 Tool 등록은 별도 작업입니다.

기간 지정: `settings`에 `start_date`와 `end_date`를 함께 전달하면 양 끝 날짜를 포함한
출근일 기준으로 계산합니다. 같은 주의 앞선 기록은 주간 연장 계산 문맥으로 유지합니다.
연동 방법·유급시간 확인·응답·제한은 [기간 계산 연동 안내](PERIOD_CALCULATION.md)를 참고하세요.

### 공통 근무기록 반환 (schema_version 1.0)

`work_records.py::parse_work_records(file_path, file_id=None, identity_key=None)`는
PDF·XLSX·HWP·HWPX·PNG/JPG/JPEG를 공통 Tool 응답
`status/data/sources/missing_inputs/error`로 반환합니다. 금액 계산과 법률 판단은 하지 않습니다.
기존 계산기의 `data.records`는 유지하고 `data.work_records`에 같은 공통 구조를 추가했습니다.
1번 폴더의 Tool 등록·API 연결은 이번 변경에 포함하지 않았습니다.

- `data`: `schema_version`, `source_format`, `records`, `issues`, `complete`, `needs_review`.
- 기록: `record_id`, `worker_id`, `date`, `check_in/check_out`, `check_out_day_offset`,
  `breaks`, `off`, `work_minutes/night_minutes`, `hourly_wage`, `source`,
  `extraction_method`, `status`, `needs_review`, `review_reasons`, `missing_fields`.
- 시각은 HH:MM, 날짜는 YYYY-MM-DD, 시급은 소수 문자열(원/시간)입니다.
  휴게는 출근일 00시 기준 `start_minutes/end_minutes`이며 익일은 1440 이상입니다.
- `source`: 불투명 파일 ID, 형식, 위치 기준, 실제 쪽 또는 추출 블록, 엑셀 시트·셀,
  문서 내부 part, 표 행·열, 좌표 기준·box를 담습니다. 확보하지 못한 값은 null입니다.
  표 행은 재구성한 표의 행이며, 한글 블록은 인쇄 쪽 번호가 아닙니다.
  시트명에 감지한 이름이 포함되면 가립니다. 원문 본문·실명·로컬 파일 경로는 반환하지 않습니다.
- 실패한 행도 `status=incomplete`로 남기고 시간·분 수를 임의로 0으로 채우지 않습니다.
  `missing_fields`는 원문 누락 확정이 아니라 **파싱 결과에서 미확정인 필드**입니다.
  이름 없는 행의 직원 ID·시급은 추정하지 않습니다. `issues`는 코드·기록 ID·위치·안내문을 담습니다.
- `complete`는 발견한 기록의 구조화 완결성이지 원본에 모든 근무일이 있다는 보증이 아닙니다.
  `parsed`도 원본 대조·법적 확인 완료가 아니며 모든 기록의 `needs_review`는 true입니다.
  OCR은 별도 확인이 필요하므로 공개 파싱 함수가 자동 승인하지 않습니다.
- `identity_key`에는 서버 내부 세션 키를 전달해야 재호출 시 같은 익명 ID가 유지됩니다.
  생략하면 호출마다 새 키를 사용합니다. 키는 응답에 넣지 않습니다.

재현 테스트: `tests/test_work_records.py` (실제 형식별 파일, 실패 행 보존, 익명 ID,
위치·동일 스키마, 기존 계산 호환). 로컬 PDF·OCR 모델이 없는 환경에서는 해당 실자료 테스트만 skip합니다.

근무표 열 제목은 `roster_headers.py::header_role()`로 공통 인식합니다.
예: `이름/성 명/근무자/직원명/근로자 성명`, `날짜/일자/근무일자`,
`출근/출근시각/출근시간`, `퇴근/퇴근시각/퇴근시간`, `휴게/휴게시간/휴식시간`,
`시급/통상시급(원)`을 지원합니다. 제목의 공백·줄바꿈·전각 문자는 정규화하지만
실제 이름·시각·금액과 원문 셀은 변경하지 않습니다.
`근무자 수` 같은 설명 문장은 이름 열로 취급하지 않으며, 같은 의미의 근무 열이 중복되면
계산을 보류하고 확인을 요청합니다. 새 표현은 이 공통 별칭 목록과 재현 테스트에 함께 추가합니다.

`roster_payroll.py::calculate_roster(path, question, settings)`는 외부 서비스 없이
질문 또는 `worker_name`과 정확히 일치하는 사람의 기록을 선택합니다.
이름 매핑은 호출 메모리 안에서만 사용하고, 반환값에는 임시 직원 ID와 선택한 기록만 넣습니다.
원본 XLSX는 기존 M1 파일 토큰·24시간 보관·삭제 정책의 보호를 받습니다.
일반 추출 캐시와 XLSX 미리보기에서는 이름 열에서 찾은 이름을 가립니다.
질문·이름·원본 셀 문구를 외부 LLM으로 전달하거나 별도 이름 캐시에 기록하지 않습니다.

지원 서식:

- 가로형: `이름 | 2026-12-14 | 2026-12-15` 머리글과 사람별 행.
  셀에는 `09:00-18:00 (휴게 12:00-13:00)` 또는 `휴무`를 기재합니다.
  다음 행의 이름 칸이 빈 경우 별도 휴게 행도 연결합니다.
- 세로형: `이름 | 날짜 | 출근 | 퇴근 | 휴게` 머리글.
  엑셀 날짜·시간 형식 셀과 문자열을 읽습니다. 연도 없는 날짜는 같은 시트의 `2026년` 같은 표기가 필요합니다.
- 자정 이후 퇴근은 확인 설정이 필요합니다. `18:00-04:00 (휴게 00:00-01:00)` 등을 지원합니다.
- 휴게가 없으면 `휴게 없음` 또는 `휴게 0분`을 명시합니다. 빈 셀·불명확한 시간·중복 날짜·수식은 총액 산출을 중단합니다.
- 동명이인은 별도 파일로 구분합니다. 같은 이름의 같은 날짜가 여러 개면 자동 합산하지 않습니다.

`settings`의 `hourly_wage`(문자열), `inputs_confirmed`, `premium_applies`,
`holidays_confirmed`, `paid_hours_confirmed`를 확인해야 금액을 반환합니다.
`holiday_dates`는 실제 휴일 날짜 배열이며 주말을 자동 휴일로 가정하지 않습니다.
`weekly_paid_hours`는 월요일 날짜를 키로 하는 확인된 주휴 유급시간입니다.
`other_paid_hours`는 기타 확인된 유급휴일 시간입니다. 빈칸·0은 합계에서 제외하며 수급 자격을 부정하는 판정이 아닙니다.
`record_type`은 `planned`(예정) 또는 `actual`(실제)입니다. 모두 법적 확정액이 아닌 세전 조건부 예상액입니다.

계산은 Decimal로 기본분·연장 가산·야간 가산·휴일 가산·입력한 유급시간을 구분합니다.
월~일, 일반 1일 8시간·주 40시간 기준이며 일·주 연장시간을 중복 가산하지 않습니다.
자정을 넘는 근무는 출근일 귀속입니다. 탄력·선택근로제·특례·공제·기지급액과 휴일 경계의 별도 법적 판정은 지원하지 않습니다.
기존 M1 검토 승인에 따른 법령 기반 계산과 분리된 사용자 확인형 예상 계산입니다.

### PDF 실행 환경 복구 (2026-12-10)

PDF용 `PyMuPDF==1.26.7`은 이 폴더의 `requirements.txt`에 이미 지정되어 있습니다. 구형 HWP는 `requirements-office.txt`의 `olefile==0.47`도 설치해야 합니다. 공통 루트 설치 명세와 API 키는 변경하지 않았습니다.

기존 가상환경이 삭제된 Codex 앱 버전의 Python을 참조하여 실행되지 않던 문제를 복구했습니다. 현재 `.venv/pyvenv.cfg`는 프로젝트 내부 `.venv/python-runtime/cpython-3.12.15-windows-x86_64-none`의 독립 Python 3.12.15를 참조합니다. 앱 업데이트에 의존하지 않으며 전역 PATH와 레지스트리는 변경하지 않았습니다. `.venv` 전체는 로컬 실행 환경으로 Git에서 제외합니다. 프로젝트를 다른 경로로 이동할 때는 가상환경을 다시 구성해야 합니다.

검증 명령 (프로젝트 루트에서 실행):

```powershell
.\3_analytics\.venv\Scripts\python.exe -B -c "import pymupdf, olefile; print(pymupdf.VersionBind, olefile.__version__)"
$env:RUN_OCR_INTEGRATION = '1'
.\3_analytics\.venv\Scripts\python.exe -B -m pytest -q -p no:cacheprovider --basetemp="$env:TEMP\m3-pdf-regression" .\3_analytics\tests
```

구조 검사는 기존 7개 핵심 모듈과 이후 추가된 명부·근무기록 모듈 6개를 명시적으로 검사합니다. 기존 공개 함수 인자 검사와 개인정보·실제 PDF/OCR 검사는 유지합니다.
