# 근로기준법.zip M2 법령·판례 검색

## 법제처 OC 설정

1. [국가법령정보 공동활용](https://open.law.go.kr/)에서 OPEN API 활용을 신청합니다. 마이페이지의 [API인증키 관리](https://open.law.go.kr/LSO/usr/usrOcInfoMod.do)에 표시된 OC를 확인합니다.
2. 저장소 루트에서 `Copy-Item 2_data_search/.env.example 2_data_search/.env`를 실행하거나 `2_data_search/.env`를 편집합니다.
3. 파일을 UTF-8로 저장하고 아래 예시 값을 본인 OC로 교체합니다. 실행 장비의 호출 IP 또는 도메인이 등록되어 있어야 합니다. `.env`는 Git에서 제외됩니다.

```dotenv
LAW_API_OC=발급받은_OC값
```

이 모듈은 프로세스 환경 변수, `2_data_search/.env`, 저장소 루트 `.env` 순서로 `LAW_API_OC`를 읽습니다.

## 조회 동작

- `search_law_articles(issue, reference_date, categories=None, limit=8)`는 현장 표현에서 일상어와 법률용어를 찾아 공식 지식베이스의 용어·조문 연계와 지능형 검색에 사용합니다. 예를 들어 ‘야근비’는 연장근로, ‘월급이 밀림’은 임금체불, ‘쉬는 시간’은 휴게시간과 연결됩니다. 조문 원문은 해당 기준일에 시행 중이던 판본에서 가져옵니다. 후보 범위는 근로기준법과 시행령, 최저임금법, 근로자퇴직급여 보장법, 산업재해보상보험법입니다.
- `fetch_law_article(law_name, article_no)`는 한국 날짜 기준 시행 판본에서 조문 전문 또는 입력한 항의 전문을 조회합니다. `제56조`, `제76조의2`, `제56조 제1항` 형식을 지원합니다.
- `search_precedents(query, limit=5)`는 `data.precedents`에 대법원 판례를, `data.administrative_cases`에 고용노동부 해석례를 각각 최대 `limit`건 반환합니다. `related_articles`의 `citation`은 공식 자료의 참조조문, `topic`은 검색 쟁점에서 유추한 조문 후보입니다. 본문 요지를 가져오지 못하면 공식 제목과 `summary_source`가 반환됩니다.
- 조회 실패가 포함된 일부 결과는 `data.warnings`로 확인할 수 있습니다. 모든 Tool은 팀의 다섯 키 응답 규격을 유지합니다.

## M3 계약서·임금 계산 연계

M1이 기존 `search_law_articles`를 호출하면, 계산 관련 질문의 응답에 `data.analytics_plan`이 추가됩니다. `standard_contract`는 표준 양식과 제17조의 확인 항목, `calculations[]`는 M3의 `calc_type`, 계약서 확인 항목, 필요한 입력 및 근거 조회 대상을 담습니다. 실제 조회한 조문은 기존 `sources`에서 확인합니다.

| 계산 유형 | 표준근로계약서에서 확인 | 계산 전에 추가 확인 |
| --- | --- | --- |
| `minwage` | 임금 단위·금액·구성, 소정근로시간, 유급휴일 | 근로 대상 기간, 산입 대상 임금과 환산 시간, 적용 시점의 최저임금 고시 및 예외 |
| `overtime` | 소정근로시간, 휴게시간, 근무일·휴일, 임금 구성 | 실제 근태, 연장·야간·휴일 시간과 중복 여부, 시간급 통상임금, 상시근로자 수와 적용 범위 |
| `annual` | 근로 시작일, 계약기간, 소정근로시간, 연차 조항 | 출근율, 발생·사용일수, 사용촉진·소멸·지급 의무, 통상임금 또는 평균임금 기준 |
| `weekly_holiday` | 소정근로시간·근로일, 유급휴일, 임금 단위 | 주별 출결, 근로관계 유지, 월급에 주휴일 임금이 포함됐는지 확인 |
| `dismissal_notice` | 입사일, 임금 구성 | 해고일·예고 여부, 법정 예외, 1일 통상임금 |
| `shutdown_allowance` | 소정근로일·근로시간, 임금 구성 | 휴업 기간과 귀책, 이미 지급한 임금, 평균·통상임금, 노동위원회 승인 |
| `wage_delay_interest` | 임금 지급일, 임금 구성 | 재직·퇴직 여부, 귀속 지급기일, 부분 지급 이력, 적용 이율·제외 기간·경과규정 |
| `average_wage` | 입사일, 임금 구성 | 산정 사유 발생일 기준 임금 이력, 제외 기간·임금, 1일 통상임금 |
| `severance` | 입사일·계약기간, 소정근로시간, 퇴직급여 조항 | 계속근로기간, 퇴직금 제도 적용 여부, 평균임금 |

M1은 `analytics_plan.calculations`의 필드를 M3가 추출한 자료와 별도 확인 자료에 연결합니다. `required_inputs`는 양 팀이 맞출 입력 필드 제안입니다. 적용 시점이 다른 급여나 연차 기간은 별도로 확인합니다.

현행 M3의 일반 주간 연장수당 계산은 `calculation_requirements.prepare_overtime_inputs(confirmed)`로 연결할 수 있습니다. 확인한 월 기본급과 연장시간을 제공하고, 상시 5인 이상, 제56조 적용, 월 환산 기준 209시간, 기본급과 월 통상임금의 일치, 주간 연장근로만 포함했다는 사실을 입력합니다. M1은 `m3_kwargs`가 있을 때 등록된 `calculate_labor(**m3_kwargs)`를 호출합니다. `missing_inputs`는 확인하지 않은 항목, `unsupported_inputs`는 입력 오류 또는 현재 산식의 범위를 벗어난 항목입니다.

```python
from importlib import import_module

prepare = import_module("2_data_search.calculation_requirements").prepare_overtime_inputs
handoff = prepare({
    "base_salary": 2_090_000,
    "overtime_hours": 10,
    "employee_count": 5,
    "ordinary_monthly_basis_hours": 209,
    "base_salary_is_monthly_ordinary_wage": True,
    "article_56_applies": True,
    "daytime_overtime_only": True,
})
# M1의 등록 도구로 호출하는 예
# if handoff["m3_kwargs"] is not None:
#     result = tools["calculate_labor"](**handoff["m3_kwargs"])
```

`m3_status: "pending"` 항목은 계산에 필요한 자료를 확인하는 단계입니다. 확장 항목의 `calc_type`은 검색 응답 내 제안 ID이며 M3에 바로 넘기면 지원되지 않는 유형입니다. `m3_status: "limited"`인 일반 주간 연장수당은 위 입력 검증을 통과할 때 호출합니다. `conditional_inputs`는 해당 조건에서 추가로 확인할 항목입니다. 해고예고일은 예고가 있었을 때 확인합니다. 일반 계약서 검토는 최저임금·연장수당·연차·주휴를 제안하며 해고·휴업·체불·퇴직에 관한 질문이 들어오면 해당 항목을 제안합니다.

[고용노동부 표준근로계약서](https://www.moel.go.kr/policy/policydata/view.do?bbs_seq=20250300356) · [최저임금위원회 연도별 결정 현황](https://www.minimumwage.go.kr/minWage/policy/decisionMain.do)

### RAG 검색과 인수인계

`workplace_sources.json`에 공식 FAQ·판결요지·부칙·별표·서식과 현장 표현 매핑 24건을 담았습니다. 검색 결과의 `data.retrieval_context`는 공식 자료 요약, 원문 링크, 법률 검색어와 추가 확인 질문을 제공합니다. Codex의 [노무 용어 매핑 스킬](labor-slang-mapper/SKILL.md)도 같은 파일을 사용합니다. 설정과 팀 연동은 [M2 인수인계](인수인계.md)를 참고하세요.

근로기준법 시행령 별표 1·2는 2025-10-23 시행 판본이고, 산재보험법 별표 2·3은 2026-07-01 시행 판본입니다. 사건 기준일이 수록 판본보다 앞서면 해당 자료를 반환하지 않습니다. 검색 결과의 `evidence[].attachment`에서 서식 번호, 판본, 장해등급별 지급일수, 유족급여 산정 기준을 가져올 수 있습니다. 장해·유족급여의 M3 계산 계획은 `pending` 상태입니다. 정부24 휴업급여 청구서는 현재 신청 절차와 증빙 안내로 사용합니다. 서류 준비 기간과 평균임금 산정 기간은 각각 확인해야 합니다.

## 화면 초안 P4 연동

P4의 `#p4-search`는 법령명, 조문 또는 쟁점을 받습니다. 검색 버튼과 Enter에서 같은 값을 서버에 전달합니다.

조문 번호만 입력하면 근로기준법을 기준으로 조회합니다. 법령명이 여럿이면 각 번호를 해당 법령에 연결합니다. 조회 범위 밖에 있는 명시 조문은 `data.unsupported_references`에 들어갑니다. 가지조문은 `제76조의2`와 `제76의2조`를 지원합니다.

| 화면 요소 | 기존 M1 API | 표시할 응답 필드 |
| --- | --- | --- |
| 법조항 검색 결과 | `GET /v1/laws/search?q=…&reference_date=YYYY-MM-DD` | `data.articles[]`의 `law`, `article`, `title`, `snippet`, `effective_date`, `url` |
| 관련 판례 · 사례 | `GET /v1/precedents?q=…&limit=5` | `data.precedents[]`, `data.administrative_cases[]`의 `case_no`, `summary`, `url`, `source_type` |

예를 들어 `근로기준법 제56조`를 입력하면 해당 판본의 조문과 함께, 별도 판례 호출에서는 해당 조문에 관련된 판례·사례를 조회할 수 있습니다. P3에서 P4로 열 때는 선택한 법령명과 조문을 검색칸에 채우고, 분석 요청의 기준일도 법조항 API에 전달할 수 있습니다.

### P4 로컬 검증 화면

`p4.html`은 화면 초안의 P4 패널을 참고한 M2 검증용 화면입니다. `p4.js`가 같은 출처의 팀 API 경로 두 개를 호출하고 검색·로딩·빈 결과·오류 상태를 표시합니다. `p4_server.py`는 팀 API와 동일한 경로로 M2 Tool을 호출하는 로컬 서버이며, 루프백 주소에서만 실행됩니다. 팀 화면 통합 시에도 위 표의 경로와 응답 필드를 사용합니다.

```powershell
python -B -m 2_data_search.p4_server
```

브라우저에서 [P4 검증 화면](http://127.0.0.1:8765/)을 열고 `근로기준법 제56조` 또는 `연장근로`를 검색합니다. 서버에서 기존 `LAW_API_OC`를 읽습니다. 인증·통신에 실패하면 해당 패널에 오류가 표시됩니다.

## 실행 및 대조

저장소 루트에서 실행합니다. 공통 의존성의 Pydantic v2를 사용합니다.

```powershell
python -B -m unittest -v 2_data_search.test_data_search
python -B -c "from importlib import import_module; m=import_module('2_data_search.search'); print(m.search_law_articles('야근비를 못 받았어요', '2025-12-01', limit=2))"
python -B -c "from importlib import import_module; m=import_module('2_data_search.fetch'); print(m.search_precedents('근로기준법 제56조', limit=2))"
```

[Korean Law MCP](https://github.com/chrisryugj/korean-law-mcp)에서 `get_law_text`에 `lawName="근로기준법", jo="제56조", efYd="20251201"`을 넣어 시행 판본을 대조할 수 있습니다. `search_decisions`에서는 `domain="precedent", query="연장근로"`로 판례를 대조할 수 있습니다. 앱의 M2 Tool은 법제처 Open API에 직접 연결합니다.

[법제처 OPEN API 활용가이드](https://open.law.go.kr/LSO/openApi/guideList.do)

## 규칙 사용 및 순서

저장소에 들어오면 아래 순서대로 문서를 확인하세요.

| 순서 | 문서 파일 | 무엇을 알 수 있나 | 필수 대상 |
|---|---|---|---|
| **1** | 00_프로젝트_기획안.md` | 기획 의도, 핵심 가치, MVP 포함/제외 범위 | 전원 |
| **2** | 01_전체_아키텍처_및_기술스택.md` | 1-Agent + Tool 구조, 4인 폴더 경계, 기술 스택 | 전원 |
| **3** | 02_화면설계도_및_API계약.md` + `_job.html` | P1~P4·계산 모달 화면 흐름과 화면↔서버 JSON 계약 | 전원 (M1·M4 핵심) |
| **4** | 03_모듈_인터페이스_및_바이브코딩_가이드라인.md` | Tool 공통 응답 규격, 함수 시그니처, 충돌 방지 7대 원칙, 미결 결정 5건 | 전원 (M2·M3 핵심) |
| **5** | 04_단계별_개발일정_및_통합계획.md` | 12/07(월) 1차 회의 ~ 12/11(금) 전체 완료 · 12/14(월) 발표 일정 및 `main/` 통합 절차 | 전원 |
| **6** | 05_모듈별_기본골조_및_AI작업지침.md` | `labor_job_scaffold.zip` 파일 구조 및 **팀원별 AI 시작 프롬프트** | 전원 (코딩 시작 시) |
| **7** | AGENTS.md` *(루트)* + `GIT_RULES.md` *(루트)* | AI 코딩 도구가 매 작업 시 자동으로 지켜야 할 경계·Git 규칙 | AI 에이전트 + 전원 |

### 역할별 빠른 진입 가이드
- **M1 김바로 (`1_agent_backend/`)**: `02` → `03` → `05` → `1_agent_backend/schemas/contracts.py` & `agent/tools.py`
- **M2 김지훈 (`2_data_search/`)**: `03` → `02`(P4) → `05` → `2_data_search/search.py` & `fetch.py`
- **M3 임이레 (`3_analytics/`)**: `03` → `02`(P2·P3) → `05` → `3_analytics/extract.py` & `calc.py`
- **M4 서민석 (`4_frontend/`)**: `_job.html` → `02` → `05` → `4_frontend/mock_response.json` & `api_client.py`
