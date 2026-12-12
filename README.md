# 근로기준법.zip

## 현재 프로젝트 실행

저장소 루트에서 PowerShell을 열고 다음 명령을 실행합니다. `.env`에는 사용하는 외부 API의 키를 로컬에서 설정합니다. `.env`는 Git에 올리지 않습니다.

```powershell
python -m pip install -r requirements.txt
python -m uvicorn dev.app:app --host 127.0.0.1 --port 8005
```

브라우저에서 `http://127.0.0.1:8005/ui/`를 열고 `http://127.0.0.1:8005/health`로 서버 상태를 확인합니다. Windows에서 `python`이 실행되지 않으면 설치된 Python 또는 `.venv\Scripts\python.exe`를 사용합니다. M2의 로컬 MCP와 M3 OCR 모델은 사용하는 기능에 따라 별도로 준비해야 합니다.

## 검증 명령

```powershell
python -m pytest -q 1_agent_backend/tests 2_data_search/test_data_search.py 2_data_search/test_document_pipeline.py 3_analytics/tests
node 4_frontend/tests/chat_state.cjs
node 4_frontend/tests/payslip_review_v2.cjs
node 4_frontend/tests/roster_form.cjs
node 4_frontend/tests/document_fallback.cjs
python -m compileall -q 1_agent_backend 2_data_search 3_analytics 4_frontend dev
```

## 구현 참고 저장소

아래 주소는 구현 중 참고한 공개 프로젝트입니다. 라이선스 표기는 각 프로젝트의 저장소에서 확인합니다.

| 영역 | 참고 프로젝트 |
| --- | --- |
| Agent 상태 흐름 | [LangGraph](https://github.com/langchain-ai/langgraph), [Retrieval Agent Template](https://github.com/langchain-ai/retrieval-agent-template) |
| 법령 인용 검증 | [Lawgent 인용 검증](https://github.com/WenzhuoXu/lawgent/blob/main/legal_helper/citations/validate.py), [lemini-pub](https://github.com/maantano/lemini-pub) |
| API 스트리밍 | [Starlette](https://github.com/encode/starlette) |
| 문서 미리보기 | [pypdfium2](https://github.com/pypdfium2-team/pypdfium2), [RapidOCR](https://github.com/RapidAI/RapidOCR), [Pillow](https://github.com/python-pillow/Pillow) |
| 법령 원문 보조 조회 | [Korean Law MCP](https://github.com/chrisryugj/korean-law-mcp) |

이 표는 설계·API 참고 출처를 정리한 것이며, 각 프로젝트의 소스가 이 저장소에 복사되었다는 뜻은 아닙니다.

근로계약서와 급여명세서, 실제 근무 상황을 함께 살펴보고 확인할 사실과 관련 법령, 수당 계산에 필요한 조건을 정리하는 서비스입니다. 대상은 근로조건을 확인하고 싶은 직장인·아르바이트·계약직·프리랜서와 영세사업자 등입니다. 계약 명칭만으로 근로자성이나 법 적용 여부를 단정하지 않으며, 결과는 법률 자문을 대신하지 않습니다.

이 README는 현재 저장소의 기획, 구조, 화면·API 계약을 함께 설명합니다. 팀의 작업·보안·통합 규칙은 [`RULES.md`](RULES.md)를 따릅니다. 아래에서 **현재 코드**와 **구현 목표**를 구분해 적었습니다.

## 기획 배경과 범위

근로계약서의 임금·근로시간을 급여명세서의 지급 내역이나 실제 근무 상황과 대조하기는 쉽지 않습니다. 안내를 받더라도 어떤 자료와 법 조항에 근거했는지 확인할 수 있어야 합니다. 실제 근무시간, 사업장 규모, 기준일처럼 문서 밖의 조건에 따라 검토할 내용도 달라집니다.

서비스는 질문과 자료에서 확인한 사실을 정리하고, 공식 조회로 확인한 법령의 출처를 함께 보여주는 것을 목표로 합니다. 계산에 필요한 값이 충분하면 산식과 가정을 밝혀 예상 금액을 제시합니다. 조건이 부족하거나 적용 여부가 불분명하면 결론 대신 추가로 확인할 항목을 안내합니다.

| 구분 | 이번 단계에서 다룰 내용 | 이번 단계에서 제외할 내용 |
| --- | --- | --- |
| 자료 | 근로계약서·급여명세서 PDF, 자연어 질문과 추가 조건 | 음성 상담, 여러 계약서의 일괄 비교 |
| 분석 | 근로조건·지급 사실 추출, 개인정보 마스킹, 공식 법령·판례 조회, 검증된 모의 계산 | 근로자성·위법 여부의 자동 확정, 모든 수당의 자동 산정 |
| 결과 | 확인한 사실과 출처, 계산 산식·가정 또는 부족한 입력 안내 | 법률 의견서, 소송·신고 전략, 기관 자동 제출 |

현재 M2는 설정된 법제처 API를 통해 기준일의 법령·사례를 조회하고, M1은 LangGraph 흐름에서 쟁점별 근거와 M3의 문서 추출·마스킹·조건부 계산을 분석 응답에 연결합니다. 웹 화면은 `dev.app`의 `/ui/`에서 제공합니다. M1은 검증된 조문이 있을 때 OpenAI로 쟁점 설명을 생성하며, 실패하면 기존 근거를 유지하고 부분 결과로 표시합니다. Mock 데이터의 법령·판례·금액을 검증된 결과로 표시해서는 안 됩니다.

## 저장소 구조와 역할

```text
AIO4_Second_Project/
├─ README.md                  # 프로젝트 개요와 화면·API 계약
├─ RULES.md                   # 팀 Git·보안·통합 규칙
├─ requirements.txt           # 현재 공통 의존성 목록
├─ 1_agent_backend/           # M1: Pydantic 모델, FastAPI 라우터, Agent 골조
├─ 2_data_search/             # M2: 법령·조문·판례 검색 골조
├─ 3_analytics/               # M3: 문서 사실 추출·마스킹·계산
├─ 4_frontend/                # M4: Mock JSON과 API 클라이언트 골조
└─ dev/app.py                 # 통합 서버 진입점
```

| 모듈 | 담당자 | 브랜치 | 현재 파일과 맡을 일 |
| --- | --- | --- | --- |
| M1 | 김바로 | `feature/baro` | `schemas/contracts.py`의 공통 모델, `api/router.py`의 경로, `agent/`의 단일 Agent·Tool 연결 |
| M2 | 김지훈 | `feature/jihun` | `search.py`, `fetch.py`의 법령·판례 조회 함수를 공식 데이터와 연결 |
| M3 | 임이레 | `feature/yire` | `extract.py`, `calc.py`의 PDF 사실 추출·마스킹·계산을 구현하고 검증 |
| M4 | 서민석 | `feature/minseok` | `mock_response.json`, `api_client.py`를 바탕으로 화면과 서버 연동 구현 |

목표 구조에서는 M1의 단일 Agent가 M2·M3 Tool을 호출하고, 결과를 검증해 M4에 전달합니다. M2와 M3는 서로를 직접 호출하지 않습니다. Tool은 `status`, `data`, `sources`, `missing_inputs`, `error` 다섯 키를 반환하며, `empty`와 `error`를 구분합니다. Tool 상태와 화면 응답 상태의 변환 규칙은 M1의 공통 계약에서 확정해야 합니다.

현재 `agent/graph.py`는 M2의 `issue_links`를 요약·강조·사례로 변환하는 일반 Python 함수입니다. `agent/openai_explainer.py`는 검증된 공개 조문 정보만 OpenAI에 보내 설명문을 생성합니다. `agent/tools.py`는 M2·M3 공개 Tool을 등록하고, `dev/app.py`는 FastAPI 라우터를 패키지로 불러옵니다. Git의 `main` 브랜치와 `dev/` 폴더는 서로 다른 개념입니다.

## 기술과 구현 상태

| 영역 | 현재 상태 | 구현 방향 또는 확인할 점 |
| --- | --- | --- |
| API 서버 | FastAPI 라우터, `dev/app.py`, 파일별 접근 토큰·24시간 보관·삭제 | 사용자 계정별 권한과 정기 백그라운드 정리 |
| 요청·응답 모델 | Pydantic v2 모델 작성 | Tool 반환값 검증과 상태 변환 규칙 확정 |
| Agent | M3 문서 추출 → M2 근거 조회 → M3 조건부 계산 → OpenAI 설명 연결 | 단일 LangGraph 구현 및 문서 사실과 쟁점의 자동 매칭 |
| 화면 | `/ui/`의 HTML·CSS·JavaScript 채팅 화면과 API 연결 | 실제 업로드·법령 조회 운영 환경에서 추가 확인 |
| 법령·판례 | M2 공식 API 조회 코드와 XML 회귀 테스트 | 운영 키·호출 권한으로 실제 종단 검증 |
| 문서·계산 | M3의 PDF·이미지·DOCX 추출·마스킹과 원본 대조 후 계산 입력 연결 | 원본 대조·법령 적용의 운영 확인 절차 |
| 테스트 | `pytest`가 의존성 목록에 있음 | 계약·정상·빈 결과·입력 부족·오류 경로 테스트 추가 |

`requirements.txt`에는 FastAPI·업로드·서버 패키지, OpenAI SDK·dotenv, 문서 처리 패키지, Pydantic·pytest 등이 적혀 있습니다. M4 클라이언트의 `httpx`, 계획 중인 LangGraph와 화면 프레임워크는 공통 의존성에 아직 반영되지 않았습니다. 화면 기술과 계산 유형의 최종 범위는 미결 사항입니다.

### M1 OpenAI 설명 생성

서버는 루트 `.env`의 `OPENAI_API_KEY`를 읽습니다. 모델을 바꾸려면 `OPENAI_MODEL`을 설정하며 코드 기본값은 `gpt-6-sol`입니다. 프로세스 환경 변수가 있으면 `.env`보다 우선합니다. 검증된 조문의 법명·조항·요약·시행일과 쟁점명만 전송하고 질문 원문, 추가 참고사항, 첨부 내용은 전송하지 않습니다. AI 응답은 쟁점 설명문에만 사용하며 조문 출처와 계산값은 M2·M3 결과를 유지합니다. 호출 또는 형식 검증에 실패하면 `partial`과 `AI 설명 생성 확인`을 반환합니다.

### M3 연결 확인

`POST /v1/files`는 PDF·PNG·JPG·JPEG·DOCX를 최대 20MB까지 `dev/uploads/`에 저장하고 불투명 `file_id`와 파일별 `access_token`을 발급합니다. 토큰 원문은 저장하지 않고 해시만 저장합니다. 저장 후 M3 기본 추출·마스킹을 호출하며 실패한 파일은 제거합니다. `POST /v1/analyze`와 `POST /v1/reviews`는 `file_access_tokens`에 해당 파일의 토큰이 있어야 문서를 읽습니다. 응답의 `documents`에는 마스킹된 `facts`, 계약서·급여명세서 점검, 위치 기준과 정밀 분석 제안이 들어갑니다. 문서 원문·사실은 OpenAI 설명 생성 입력에 포함되지 않습니다.

분석 호출 순서는 **M3 문서 추출 → M2 기준일 법령 조회 → M3 계산 → 검증된 법령만 이용한 OpenAI 설명**입니다. 첫 분석에서 문서 수치를 자동 계산하지 않습니다. 원본·개인정보를 확인한 검토자는 `confirmed_inputs`에 `document_review_confirmed`, `privacy_review_confirmed`, `confirmed_fact_fields`(예: `["monthly_salary"]`)와 계산 조건을 담아 `POST /v1/reviews`로 승인 기록을 생성합니다. 이후 동일한 질문·기준일·분류·문서 ID·확인 입력과 발급된 `review_id`를 `POST /v1/analyze`에 보내야 계산이 가능합니다. `review_id` 없이 직접 전달한 확인 플래그는 무시하고 `승인된 검토 기록 필요`를 반환합니다. 문서가 여러 개면 `calculation_file_id`로 계산에 사용할 파일을 지정합니다. 결과의 `calculations`에는 `formula`, `document_evidence`, `law_refs`가 보존됩니다.

검토 API는 루트 `.env`의 `M1_REVIEW_API_KEY`를 `X-M1-Review-Key` 헤더로 요구합니다. 승인 기록은 원문·금액 대신 요청 해시, 업로드 파일 SHA-256, 검토자 표시명과 시간을 `dev/reviews/`에 저장하고 HMAC 서명합니다. 승인 유효기간은 24시간이며 파일·요청값이 바뀌면 재검토해야 합니다. 공유 키를 가진 검토자만 승인할 수 있지만 표시명은 개인별 로그인 인증이 아니므로 실제 검토 절차는 운영 단계에서 확정해야 합니다. 키 값과 파일 접근 토큰은 문서·로그·Git에 넣지 않습니다.

업로드 파일은 생성 후 24시간까지만 접근할 수 있습니다. 업로드·분석·검토·삭제 요청 시 만료된 M1 관리 파일과 메타데이터를 정리합니다. 토큰 소유자는 `DELETE /v1/files/{file_id}`에 `X-M1-File-Token` 헤더를 보내 조기 삭제할 수 있으며, 삭제된 파일의 승인 기록은 사용할 수 없습니다. 이전 구현에서 발급한 토큰 없는 파일 ID는 새 접근 검사에 맞춰 다시 업로드해야 합니다. 이 단계는 파일별 비밀 토큰에 의한 접근 제어이며 사용자 계정·권한별 관리나 정기 백그라운드 삭제 작업은 아직 없습니다.

M2 계획의 `overtime`, `minwage`, `annual`, `weekly_holiday`, `employer_injury_compensation`을 M3 산식에 연결합니다. 산재보험 휴업급여인 M2 `injury`는 M3의 사용자 재해보상 산식과 다르므로 계산하지 않습니다. 업로드 권한·보관 기간·삭제 정책과 M4 화면 연결도 후속 작업입니다. M3의 선택적 Granite 정밀 분석은 기본 API에서 실행하지 않습니다.

## 화면 흐름

네 단계는 구현 목표입니다. 현재 저장소에는 실제 화면 파일이 없습니다.

1. **P1 질문하기:** 자연어 질문을 입력하고 필요하면 근로계약서나 급여명세서를 첨부합니다. 질문 모델의 최대 길이는 2,000자이며 분야 선택은 선택 사항입니다.
2. **P2 추가 참고사항:** 실제 근무시간, 휴게시간, 사업장 인원처럼 문서에 없는 조건을 더합니다. 파일 처리 결과가 확인되기 전에는 개인정보 가림이 완료됐다고 표시하지 않습니다.
3. **P3 분석 결과:** 확인한 사실과 법령 근거, 검증된 계산 결과를 항목별로 봅니다. 각 항목에서 조문·출처, 문서 근거 문구·페이지, 계산 산식·가정을 펼쳐볼 수 있게 합니다. 값이 부족하면 필요한 입력을 보여줍니다.
4. **P4 법령·판례 조회:** 관련 조문이나 판례를 직접 검색하고 출처와 시행일을 확인합니다. 조회 결과가 없거나 오류가 나면 그 상태를 그대로 알립니다.

화면은 `completed`, `partial`, `needs_input`, `out_of_scope`, `failed`를 각각 처리해야 합니다. 개인정보가 가려지지 않은 문서 원문은 외부 LLM에 자동 전송하지 않으며, 사용자에게 보이는 최종 결과에는 면책 고지를 표시합니다.

## API와 데이터 계약

다음 경로는 현재 `1_agent_backend/api/router.py`에 선언돼 있습니다. **선언된 경로가 실제 기능의 완료를 뜻하지는 않습니다.** P4를 별도 경로로 유지할지도 팀에서 결정해야 합니다.

| 메서드 | 경로 | 입력·출력 | 현재 상태 |
| --- | --- | --- | --- |
| `GET` | `/health` | `status`, `version` | 고정 상태 응답 코드 |
| `POST` | `/v1/files` | 업로드 파일 → `FileUploadResponse` | 파일 저장·M3 기본 추출·마스킹 연결 |
| `DELETE` | `/v1/files/{file_id}` | 파일 접근 토큰 → 삭제 결과 | 원본·메타데이터 조기 삭제 |
| `POST` | `/v1/reviews` | 검토자 키 + 요청·확인값 → `review_id` | 요청·파일 해시를 묶어 24시간 승인 |
| `POST` | `/v1/analyze` | `AnalyzeRequest` → `AnalyzeResponse` | M2 법령·M3 문서·조건부 계산·OpenAI 설명 연결. `additional_note`는 M2 법령 검색 쟁점에 전달되며 OpenAI 설명 생성 입력에는 직접 포함되지 않습니다. |
| `GET` | `/v1/laws/search` | `q`, `reference_date` → Tool 응답 | M2 공식 법령 조회 |
| `GET` | `/v1/precedents` | `q`, `limit` → Tool 응답 | M2 공식 판례·해석례 조회 |

`AnalyzeRequest`는 `question`, `categories`, `additional_note`, `file_ids`, `file_access_tokens`, `confirmed_inputs`, `reference_date`, `review_id`를 받습니다. `AnalyzeResponse`는 `status`, `summary_items`, `issue_links`, `documents`, `calculations`, `precedents`, `missing_inputs`, `disclaimer`로 구성됩니다. `summary_items`에는 `severity`, `law_refs`, `source_highlights`가 들어갑니다. 현재 모델의 `severity` 값은 `danger`, `warning`, `ok`이며, 계산 유형 값은 `overtime`, `minwage`, `annual`, `injury`입니다. 계산은 M2 계획과 승인된 입력, M3 검증이 맞는 유형에서만 실행합니다.

### 분석 요청 예시

```json
{
  "question": "계약서의 근무시간과 실제 근무시간이 다릅니다. 수당을 확인하고 싶습니다.",
  "categories": ["근로계약", "급여·수당"],
  "additional_note": "11월에 연장근무를 했습니다.",
  "file_ids": [],
  "reference_date": "2026-12-01"
}
```

### 추가 입력이 필요한 경우의 응답 형식

아래는 필드 형태를 보여주는 예시입니다. 실제 분석 결과나 법률 판단을 나타내지 않습니다.

```json
{
  "status": "needs_input",
  "summary_items": [
    {
      "topic_id": 1,
      "severity": "warning",
      "title": "계산 조건 확인 필요",
      "description": "수당을 계산하려면 기준급과 근무시간을 확인해야 합니다.",
      "law_refs": [],
      "source_highlights": []
    }
  ],
  "calculations": [],
  "precedents": [],
  "missing_inputs": ["기준급", "근무시간"],
  "disclaimer": "본 서비스는 일반적인 법령 정보 제공이며 법률 자문이 아닙니다."
}
```

`4_frontend/api_client.py`에는 Mock/실서버 분석 요청과 법령 검색 메서드만 있습니다. 파일 업로드와 판례 조회 메서드는 아직 없습니다. `4_frontend/mock_response.json`의 완료 상태와 법령·금액은 개발용 예시이며, 공식 조회와 계산 검증을 거친 결과로 간주하지 않습니다.

## 다음 작업과 검증 기준

1. 공통 모델, Mock JSON, Tool 반환값을 대조해 상태·필드·import 방식을 합의합니다.
2. M2의 예시 반환을 공식 법령·판례 조회로 바꾸고 출처와 기준일을 검증합니다.
3. 업로드 파일의 안전한 저장과 `file_id` 관리, M3 추출·마스킹을 연결합니다.
4. 합의된 계산 유형을 구현하고 입력값·산식·단위·가정을 손계산과 대조합니다.
5. 화면 기술과 P4 API 방식을 확정한 뒤 정상·빈 결과·입력 부족·범위 밖·오류 흐름을 표시합니다.
6. `dev/` 통합 환경에서 대표 사례 5종과 테스트·문법 검사를 수행합니다.

실제 조회 결과만 법령·판례 근거로 제시하고, 마스킹 여부가 불분명한 원문은 외부로 보내지 않습니다. 구현과 검증이 끝나지 않은 기능은 화면이나 시연에서 지원되는 것처럼 표시하지 않습니다.
