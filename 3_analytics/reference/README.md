# 공식 서식 자료와 RAG 준비 데이터

원본 출처는 고용노동부의 2025-03-07 게시물입니다.
https://www.moel.go.kr/policy/policydata/view.do?bbs_seq=20250300356
2026-12-07 공식 첨부를 다시 다운로드하여 기존 원본과 해시가 동일함을 확인했습니다.
더 최근의 고용노동부 일반 배포본은 확인하지 못했습니다. 게시일을 법령 시행일로 취급하지 않습니다.
기관·업종별 별도 서식 전체의 최신성을 검증했다는 의미는 아닙니다.

## 보관 자료

- general_contract_moel_2025.hwp: 게시물의 공식 첨부 원본.
- contract_forms_moel_2025.txt: 해당 HWP에서 추출한 5종 계약서와 친권자 동의서.
- contract_forms_catalog.json: 유형별 제목·문단 범위·절 번호·원문 해시.
- template_chunks.jsonl: 서식·절 단위의 검색 준비용 61개 조각.
- minimum_wage_rates.json: 2026년 적용 시급과 확정된 2027년 적용 시급·효력 기간·출처.
- minimum_wage_decisions.html: 최저임금위원회 공식 연도별 결정 현황 원문. 해시로 확인.
- calculation_sources.json: 계산 산식 조사에 사용한 공식 출처와 범위.
- payslip_sources.json: 급여명세서 기재 항목의 공식 참고 자료.

이전 기관용 PDF·텍스트·source.json과 중복 일반 작성 안내 HTML·텍스트·출처 JSON은
삭제했습니다. 분석과 검색은 위 최신 확인 원본·동일 원문 파생 데이터에만 의존합니다.

HWP 텍스트는 일회성 준비 도구로 OLE BodyText의 PARA_TEXT 레코드를 읽어,
압축을 해제하고 HWP 제어코드를 제거한 UTF-16LE 문자열입니다.
추출 준비에 olefile을 사용했으나 제품 실행에는 필요하지 않습니다.
페이지·표 배치를 복원한 결과가 아니므로 page는 null입니다.
동의서 인적사항의 완성도 점검과 단시간 표 셀의 자동 대응은 구현하지 않았습니다.
기관용 PDF나 2019년 서식은 보관하지 않습니다.
외국인·농축산업 등 이번 2025 첨부에 없는 서식은 지원 대상으로 표시하지 않습니다.

## RAG는 어떻게 연결하나

현재는 template_search.py에서 원문 조각의 로컬 검색까지 구현했습니다.
임베딩·벡터 DB·생성 답변은 없습니다. RAG 중 검색(Retrieval) 단계의 독립 도구입니다.
소수의 정해진 기재 항목을 확인하는 현재 로직은 document_check.py의 규칙으로 처리합니다.
RAG는 사용자 표현이 다양할 때 관련 서식·작성 안내를 찾아 Agent에 전달하는 역할입니다.
검색 성공이 기재 충족·위법·계산 가능을 의미하지 않습니다.

1. M3에서 검증한 공개 서식만 reference에 보관합니다. 업로드된 계약서 원문을
   이 공용 인덱스에 섞지 않습니다. 사용자 문서는 별도 요청 범위에서 마스킹·권한을 확인합니다.
2. template_chunks.jsonl의 text를 검색 대상으로 사용합니다. 문서 제목·절·표를 함께
   유지합니다. 단시간 표의 표제와 행 관계를 중간에서 잘라내지 않습니다.
3. 인덱스는 팀의 검색 담당 M2와 합의한 한 곳에서 관리하고
   reference_kind=template, template_id, document_id, publication_date로 구분합니다.
   법령 인덱스에는 reference_kind=law를 사용해 참고 서식을 법조문으로 인용하지 않게 합니다.
4. 현재 M3의 search_standard_templates가 질문과 선택 서식 ID로 로컬 검색합니다.
   추후 M2 검색 구조에 통합한다면 동일 데이터를 재사용하고 검색 구현을 중복 관리하지 않습니다.
   필요하면 같은 조각에 임베딩 검색을 추가합니다. 새 DB·임베딩 패키지는 공통 의존성 합의 후 도입합니다.
5. 검색 결과는 chunk_id, 원문 text, source_url, template_id, 문단 범위를 함께 반환합니다.
   M1의 기존 단일 Agent가 이 자료와 M3의 facts/review를 읽고 필요한 법령을 M2에서 별도로 조회합니다.
6. 계산은 관련 문서 검색이나 LLM 출력 자체로 수행하지 않고 calc.py의 입력 확인을 거칩니다.
7. 서식이 개정되면 원본·해시·catalog·chunks를 함께 갱신하고 해당 document_id의 구버전
   인덱스를 교체합니다. 시행일이 없는 참고 서식에 임의 시행일을 만들지 않습니다.

현재 chunk 키: chunk_id / document_id / template_id / title / text / source_url /
publication_date / effective_date / paragraph_start / paragraph_end / page /
reference_kind / legal_rule. 이 형식은 M3 준비 데이터이며 공통 Tool 계약을 새로 정의한 것이 아닙니다.
M2 검색 응답에 추가할 필드는 팀원과 합의해야 합니다.

RAG 연결 요청 프롬프트:

> 기존 M2 검색 코드를 먼저 확인해줘. M3 reference/template_chunks.jsonl을
> 기존 검색 구조에 reference_kind=template으로 구분해 연결하고 별도 Agent를 만들지 마.
> 법령 원문과 참고 서식의 출처를 구분하고 chunk_id·공식 URL·문단 범위를 보존해줘.
> 업로드 개인정보를 공용 인덱스에 저장하지 마. 기존 데이터 형식과 다른 필드가 있으면
> 차이와 영향부터 설명하고 공통 계약은 합의 후 변경해줘. 검색 결과만으로 위법을
> 확정하거나 수치를 생성하지 말고 확인된 값만 기존 M3 calculate_labor에 전달해줘.
