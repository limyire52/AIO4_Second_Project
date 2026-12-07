---
name: labor-slang-mapper
description: 한국 노동관계 질문의 현장어·은어를 근로기준법.zip M2 자료로 해석하고 korean-law MCP로 법령·별표·판례를 확인한다. 꺾기, 포괄임금, 대휴, 권고사직, 수습, 3.3% 계약, 태움 등 사실에 따라 쟁점이 갈리는 질문에 사용한다.
---

# 직장인 노무 용어 매핑

1. 근로기준법.zip 저장소 루트에서 `python -B -m 2_data_search.workplace_retrieval --reference-date YYYY-MM-DD "현장 표현"`을 실행해 `matches`를 읽는다. Windows에서 `python`을 찾을 수 없다면 `codex mcp get korean-law`에 표시된 Python 실행 경로를 사용한다. 사건일을 모르면 먼저 확인하고, 용어 후보만 볼 때는 `--reference-date`를 생략할 수 있다. CLI 실행이 어려우면 공통 사전인 `2_data_search/workplace_sources.json`에서 관련 레코드를 읽는다. 저장소 밖에서 스킬을 쓰는 경우 먼저 프로젝트 작업 폴더를 찾는다.
2. `expressions`, `search_terms`, `law_targets`를 쟁점 후보로 사용하고 `clarifications`에서 결론을 바꿀 사실만 확인한다. `꺾기`는 사업주 지시와 자발적 조기퇴근을, `대휴`는 사전 휴일대체와 사후 보상휴가를, `권고사직 종용`은 근로자의 사직 동의와 회사의 일방적 종료를 구분한다. 연장근로·연차·해고 등 적용 범위가 달라지는 쟁점은 상시근로자 수와 근로기준법 시행령 별표 1을 함께 확인한다.
3. 연결된 `korean-law` MCP의 `get_law_text`에 법령명, `jo`, 사건 기준일 `efYd`(YYYYMMDD)를 넘긴다. 도구 스키마에서 `mst`가 필요하면 `search_law` 결과의 편년 정보를 확인한다. 별표는 `get_annexes(lawName, date)`로, 관련 판단은 `search_decisions(domain="precedent", query=법률 검색어)`로 찾고 `get_decision_text`에서 판시사항을 확인한다. 필요하면 `discover_tools`와 `execute_tool`로 고용노동부 해석례 도구를 찾는다. 외부 조회 도구에는 법률 검색어·조문·기준일만 전달하고 개인 식별 정보나 상담 원문은 제외한다.
4. MCP가 연결되지 않거나 조회에 실패하면 프로젝트 M2의 법제처 직접 조회 또는 국가법령정보센터 원문을 사용한다. 답변에 실제 조회한 경로, 적용 날짜, 확인된 조문이나 사건번호를 표시한다. 로컬 요약만 확보한 항목은 원문 확인이 필요한 후보로 표시한다.
5. 답변에는 가능한 법적 쟁점, 결론을 가르는 사실, 확인한 공식 근거, 사용자가 챙길 자료를 담는다. 기록·지급 명세가 없거나 요건이 불명확하면 조건부로 설명한다.
