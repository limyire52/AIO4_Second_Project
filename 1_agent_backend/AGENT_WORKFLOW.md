# M1 LangGraph 및 인용 검증

이 복사본은 `C:\tmp`에서만 수정했습니다. Git 프로젝트 폴더에는 반영하지 않았습니다.

## 실행

공통 `requirements.txt`를 설치한 뒤 `1_agent_backend/requirements-m1.txt`를 추가 설치합니다. 공통 의존성 파일은 팀 관리 대상으로 두었습니다.

```powershell
python -m pip install -r requirements.txt
python -m pip install -r 1_agent_backend/requirements-m1.txt
python -m unittest -q 1_agent_backend.tests.test_agent 1_agent_backend.tests.test_openai_explainer
python -m pytest -q 1_agent_backend/tests/test_citation_workflow.py
```

## 품질 게이트와 실행 추적

M1 변경은 고정 평가 데이터셋을 통과해야 합니다. 데이터셋은
`1_agent_backend/evals/cases.py`, 실행기는 `1_agent_backend/evals/run_evals.py`입니다.

```powershell
.venv/Scripts/python -m 1_agent_backend.evals.run_evals
.venv/Scripts/python -m pytest -q 1_agent_backend/tests/test_eval_gate.py
```

게이트 기준은 `pass_rate`, `citation_precision`, `missing_input_recall` 모두 1.0입니다.
같은 리포트에 `status_accuracy`, 지연 p50·p95, 평균 단계 수, 평균 Tool 호출 수가 들어갑니다.
스크립트 모드는 고정 Tool로 상태 전이와 검증 경계만 잽니다. 실제 품질·지연 기준선은
`--live`로 같은 질문을 실제 M2·OpenAI에 보내 측정합니다. 실제 문서 경로는 데이터셋에 아직 없고,
기존 문서 통합 테스트가 그 경계를 맡습니다.

각 실행은 `dev/traces/YYYY-MM-DD.jsonl`에 노드 이벤트를 남깁니다. 기록 항목은
`run_id`, 노드 이름, 상태 코드, 소요 시간, Tool 상태 횟수, 응답 개수입니다.
질문 원문·문서 본문·금액·모델 추론은 기록하지 않습니다. `M1_TRACE=off`로 끄고,
`M1_TRACE_DIR`로 위치를 바꿉니다. 실행 ID는 서버 로그에도 남습니다.

단계 예산은 `M1_MAX_TOOL_STEPS`(기본 8)입니다. 한도를 넘으면 새 조회를 열지 않고
확인된 근거만 남긴 뒤 `needs_input`과 범위 축소 안내를 반환합니다.

설명 검증은 이제 문장 단위입니다. 확인되지 않은 조문·판례·수치가 있는 문장만 지우고
나머지 문장은 유지합니다. 남는 문장이 없으면 안전한 안내로 바꿉니다. 바뀐 설명은
`matched_issues`와 최종 답변에도 함께 전파합니다.

## 업로드 재사용과 원문 근거 표시

`POST /v1/files`에서 M3가 만든 마스킹된 추출 결과를 파일 해시와 함께
`dev/uploads/<file_id>.extraction.json`에 저장합니다. M1 분석은 같은 파일의
추출 결과가 있으면 OCR을 다시 실행하지 않습니다. 원본이나 캐시가 바뀌면 재추출하고,
파일 삭제·24시간 만료 때 캐시도 삭제합니다. 서버 로그에는 업로드 추출 시간,
전체 업로드 시간, 분석 시간, 법령 조회 시간, AI 설명 시간과 캐시 적중 여부가 기록됩니다.

결과 화면 상단은 PDF와 PNG/JPG의 원문 쪽 이미지를 표시합니다. DOCX는
원본 서식을 정확히 복원할 변환기가 없어 추출 문단·표 행을 이미지로 재구성해
표시합니다. DOCX의 `page` 값은 인쇄 쪽수가 아닌 논리 블록 번호입니다.
처음에는 문서 근거의 첫 위치를 자동 선택합니다. 근거 카드의 `원문에서 보기`를
누르면 해당 부분을 열고, PDF 내장 문자 위치 또는 OCR 문구가 고유하게
일치하는 경우에만 하이라이트합니다. 불확실한 일치에는 임의의 위치를 표시하지 않습니다.
원문 이미지와 위치 API는 모두 파일 접근 토큰이 필요하며 응답 캐시를 금지합니다.
DOCX 이미지의 위치 표시는 재구성한 문단·표 행 단위이며 원본 인쇄 좌표가 아닙니다.
원문에는 개인정보가 남아 있을 수 있으므로 화면에서 원본 확인을 안내합니다.

참고한 오픈소스의 주소는 관련 코드 주석에 적었습니다. 코드는 복사하지 않았습니다.

## 흐름


`graph.run_agent()`는 `workflow.run_workflow()`를 호출합니다. 단일 LangGraph에서
`prepare → documents → decide`를 거친 뒤 Agent가 관찰한 상태에 따라 M2 법령 조회,
M3 계산 조건 확인, 근거 조립 또는 종료를 선택합니다. 법령 조회가 비었으면 최대 한 번
검색 범위를 보완해 재조회합니다. Tool Observation 상태와 호출 횟수는 Agent 상태에
기록되며 M2·M3의 기존 Tool 함수와 5개 키 결과 계약을 유지합니다.

다음 행동을 고르는 모델에는 사용자 질문·원문·추출 사실·금액을 보내지 않습니다.
허용된 행동, 법령 조회 상태, 계산 계획 유무, 검토 승인 여부, 재조회 횟수만 전달합니다.
모델 응답은 허용 목록으로 다시 검사하고, 오류 시 제한된 기본 경로로 돌아갑니다.
계산은 기존 M3의 입력·근거 검증과 M1의 승인 기록 조건을 계속 적용합니다.

`POST /v1/analyze/stream`은 NDJSON으로 실제 노드 진행 이벤트를 보내고 마지막에
검증된 결과를 보냅니다. 기존 `POST /v1/analyze`도 유지합니다. M4 로딩 화면은
이 스트림을 읽어 Tool 선택·조회·재조회·검증 단계를 표시합니다. 이벤트에는 문서 원문,
사용자 질문, 모델의 내부 추론 내용을 넣지 않습니다. 진행률 퍼센트는 표시하지 않습니다.

`validate` 노드는 최종 설명의 명시적 조문·사건번호를 M2가 반환한 쟁점별 근거 및 판례와 대조합니다. 확인되지 않은 인용이 있으면 해당 설명을 안전한 안내로 바꾸고 `partial` 및 `missing_inputs`를 반환합니다. 파일 접근, 검토 승인, 마스킹, 계산 정책은 기존 M1 보조 함수를 그대로 사용합니다.

이 단계는 **인용의 존재 대조**입니다. 법령 해석이나 문장 전체가 해당 조문의 취지에 맞는지는 자동으로 확정하지 않습니다. M2가 반환한 출처의 `verified` 값은 계속 M2의 책임입니다. 새 코드는 외부 저장소를 복사하지 않고 구조를 참고해 작성했으며, 참고한 코드 위치와 라이선스는 각 수정 파일의 주석에 기록했습니다.

## 현장 용어 스킬과 Korean Law MCP 선택

M1 `understand` 단계는 `retrieve_workplace_skill`을 통해 M2의
`workplace_sources.json`을 로컬에서 검색합니다. 현장 표현이 실제로 일치할 때만
공식 법률 검색어를 M2 조회에 보태고 Tool 선택을 Observation에 기록합니다.
이는 Codex의 `SKILL.md`를 서버에서 실행하는 방식이 아니라, 그 스킬이 사용하는
검증된 공통 자료를 Agent Tool로 연결한 것입니다.

M2가 검증된 조문을 반환하고 질문이 법령 원문·근거 확인을 요구하거나 현장어가
매칭되면 M1은 로컬 `korean-law-mcp`의 `get_law_text`를 한 번 보충 조회합니다.
MCP에는 법령명·조문·기준일만 보내며 질문, 문서 원문, 개인정보는 보내지 않습니다.
MCP 단독 결과로 법령 인용이나 계산 결과를 만들지 않습니다. 런타임 부재·오류 시
기존 M2 결과로 응답하며 MCP 상태는 Observation에 기록합니다.

MCP 실행 패키지는 `2_data_search/인수인계.md`의 고정 버전 설치 명령으로
`2_data_search/.mcp-runtime`에 설치합니다. 설치 경로는 Git에서 제외됩니다.
환경 변수 `M1_KOREAN_LAW_MCP=off`로 서버의 MCP 보충 조회를 끌 수 있습니다.
Codex CLI의 `codex mcp` 등록은 이 서버 내부의 로컬 MCP 호출에 필요하지 않습니다.
