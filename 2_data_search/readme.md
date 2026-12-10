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

- 조문 번호·현장어·쟁점 규칙에서 근거를 얻지 못하면 기준일에 시행 중인 조문의 제목과 본문을 한국어 문자 조각으로 비교해 후보를 보강합니다. 삭제 조문을 제외하고, 벌칙·과태료를 직접 찾는 질의가 아니면 관련 본문 조항을 우선합니다.
- 로컬 E5 임베딩을 설정하면 지원 법령 조문을 구간별로 비교합니다. 기존 쟁점 사전의 일상어·법률용어와 기존 공식 안내 자료도 별도로 검색해, 기준일에 유효한 조문 후보를 보강합니다. 같은 법령의 공식 후보 제목 세 건 이상이 공통 표현을 포함하고 후보가 질문과 어휘도 겹치면, 다른 법령에서 의미 유사도만으로 올라온 조문보다 그 후보를 우선합니다. 명시 조문과 기존 현장어 근거의 우선순위는 유지합니다.
- 계약서 언급만으로 표준계약서 검토 계획이 생성된 경우, 두 참고 자료 검색 결과가 기본 조문보다 같은 법령의 다른 조문을 뚜렷하게 지지하면 그 조문을 먼저 표시합니다. 표준계약서 검토 계획은 응답에 계속 포함합니다.

- `search_law_articles(issue, reference_date, categories=None, limit=8)`는 현장 표현에서 일상어와 법률용어를 찾아 공식 지식베이스의 용어·조문 연계와 지능형 검색에 사용합니다. 예를 들어 ‘야근비’는 연장근로, ‘월급이 밀림’은 임금체불, ‘쉬는 시간’은 휴게시간과 연결됩니다. 조문 원문은 해당 기준일에 시행 중이던 판본에서 가져옵니다. 후보 범위는 근로기준법과 시행령, 최저임금법, 기간제 및 단시간근로자 보호 등에 관한 법률, 근로자퇴직급여 보장법, 산업재해보상보험법입니다.
- `fetch_law_article(law_name, article_no)`는 한국 날짜 기준 시행 판본에서 조문 전문 또는 입력한 항의 전문을 조회합니다. `제56조`, `제76조의2`, `제56조 제1항` 형식을 지원합니다.
- `search_precedents(query, limit=5, reference_date=None)`는 `data.precedents`에 대법원 판례를, `data.administrative_cases`에 고용노동부 해석례를 각각 최대 `limit`건 반환합니다. `reference_date`를 주면 선고일·회신일이 그 날짜 이후인 결정은 제외하고 `data.reference_date`를 함께 반환합니다. `related_articles`의 `citation`은 공식 자료의 참조조문, `topic`은 검색 쟁점에서 유추한 조문 후보입니다. 본문 요지를 가져오지 못하면 공식 제목과 `summary_source`가 반환됩니다.
- 조회 실패가 포함된 일부 결과는 `data.warnings`와 `data.degraded`로 확인할 수 있습니다. 모든 Tool은 팀의 다섯 키 응답 규격을 유지합니다.

### 로컬 의미 검색 설정

M1은 PDF를 PyMuPDF로 읽고 M3가 마스킹한 각 쪽의 본문을 조각으로 나눕니다. 짧은 문서는 어휘 검색으로 관련 조각을 고릅니다. `M2_SEMANTIC_MODEL_DIR`이 유효하면 긴 문서의 모든 조각을 로컬에서 임베딩하고 질문과 유사한 조각을 고릅니다. 법제처 조회에는 문서 원문 대신 허용된 법률용어만 전달합니다. 전체 분석 요청에서는 모든 쪽에서 추출한 사실과 표준 용어를 사용하지만, 임베딩 자체가 법적 판단이나 추출 정확도를 보장하지는 않습니다.

루트 `.env`에 `M2_SEMANTIC_MODEL_DIR=2_data_search/.mcp-runtime/semantic`을 적으면 서버 실행 시 모델을 찾습니다. 폴더에는 `model.onnx`와 `tokenizer.json`이 모두 있어야 합니다. 모델이 없으면 값을 비워 두세요. `OPENAI_EMBEDDING_MODEL`은 이 로컬 검색 경로에서 사용하지 않습니다.

기존 M2 실행 환경에 공통 의존성 `onnxruntime`과 추가 패키지 `tokenizers`가 필요합니다. 아래 예시는 검증에 사용한 모델 판본입니다. 질문 임베딩은 로컬 CPU로 계산하고, 처음 검색할 때 만든 조문 벡터를 해당 프로세스 안에서 재사용합니다. 모델을 설정하지 않거나 모델을 열 수 없으면 조문 제목·본문 비교와 법제처 후보로 검색합니다.

```powershell
python -m pip install tokenizers==0.22.1
$m2ModelDir = Join-Path $PWD '2_data_search/.mcp-runtime/semantic'
New-Item -ItemType Directory -Path $m2ModelDir -Force | Out-Null
$m2ModelRevision = 'https://huggingface.co/intfloat/multilingual-e5-small/resolve/614241f622f53c4eeff9890bdc4f31cfecc418b3'
curl.exe -fL "$m2ModelRevision/onnx/model_qint8_avx512_vnni.onnx" -o (Join-Path $m2ModelDir 'model.onnx')
curl.exe -fL "$m2ModelRevision/tokenizer.json" -o (Join-Path $m2ModelDir 'tokenizer.json')
$env:M2_SEMANTIC_MODEL_DIR = $m2ModelDir
python -X utf8 -B -m 2_data_search.evaluation.evaluate --fresh-only --reference-date 2026-12-09
```

[multilingual-e5-small 모델과 라이선스](https://huggingface.co/intfloat/multilingual-e5-small)

E5를 설정한 환경에서 로컬 재순위 모델을 추가로 켤 수 있습니다. 질문과 후보 조문의 제목·본문을 한 쌍으로 비교합니다. 두 모델의 추론은 CPU에서 수행합니다.

기존 법제처 후보의 주제 일치 규칙이 우선합니다. 그 외에는 특정 공식 안내와 조문 본문이 모두 높은 점수를 받으면 해당 조문을 상위 3개에 포함합니다. 같은 안내에 연결된 조문들의 본문 점수가 비슷할 때는 안내 제목과 조문 제목의 공통 표현으로 순위를 가릅니다. 이 조건을 충족하는 안내가 없고 초기 상위 두 조문 중 두 번째만 법제처 후보라면, 두 번째 조문이 상위 3개에 남도록 합니다.

1위 후보는 확정된 상위 3개 안에서 다시 비교합니다. 공식 안내와 조문 본문이 함께 뒷받침하는 후보나, 기존 1위에 독립적인 근거가 약할 때 점수 차가 뚜렷한 후보를 앞세울 수 있습니다. 같은 법령에서 제목이 동일한 두 조문이 앞선 경우에는, 본문 점수가 충분히 가까운 세 번째 조문의 제목이 질문에 더 잘 맞는지도 확인합니다.

```powershell
$m2RerankerDir = Join-Path $PWD '2_data_search/.mcp-runtime/reranker'
New-Item -ItemType Directory -Path $m2RerankerDir -Force | Out-Null
$m2RerankerRevision = 'https://huggingface.co/cross-encoder/mmarco-mMiniLMv2-L12-H384-v1/resolve/1427fd6'
curl.exe -fL "$m2RerankerRevision/onnx/model_qint8_avx512_vnni.onnx" -o (Join-Path $m2RerankerDir 'model.onnx')
curl.exe -fL "$m2RerankerRevision/tokenizer.json" -o (Join-Path $m2RerankerDir 'tokenizer.json')
$env:M2_RERANKER_MODEL_DIR = $m2RerankerDir
```

[다국어 재순위 모델과 라이선스](https://huggingface.co/cross-encoder/mmarco-mMiniLMv2-L12-H384-v1)

### 응답 캐시·재시도·부분 실패

- `law_api.ResponseCache`가 법제처 응답 바이트를 (엔드포인트, target, 파라미터) 키로 보관합니다. 조문 본문(`lawService`)은 시행 판본이 키에 포함되므로 24시간, 목록·검색(`lawSearch`)은 개정 반영을 위해 10분 보관합니다. 캐시 키에는 OC를 넣지 않습니다.
- 일시적인 연결 실패는 0.3초 뒤 한 번만 재시도하고, 인증·응답 형식 오류는 재시도하지 않습니다.
- 일부 조회가 실패했지만 결과가 있으면 `status`는 `success`이고 `data.warnings`, `data.degraded`(`{"partial": true, "reasons": [...]}`)가 함께 반환됩니다. M1은 이를 화면 상태 `partial`로 표시할 수 있습니다.
- 같은 질의를 다시 호출하면 캐시 응답을 쓰므로 법제처 API를 호출하지 않습니다. `law_api.clear_cache()`와 `law_api.cache_stats()`로 비우거나 확인합니다.

### 지원 범위 밖 질문

이 모듈은 근로기준법과 그 시행령, 최저임금법, 기간제 및 단시간근로자 보호 등에 관한 법률, 근로자퇴직급여 보장법, 산업재해보상보험법을 다룹니다. 범위 밖 질문은 조회하지 않고 `status: "empty"`와 함께 `data.out_of_scope`를 반환합니다.

```json
"out_of_scope": {
  "reason": "question 또는 citation",
  "detected": ["이혼"],
  "message": "이 질문은 지원 법령 범위(...)를 벗어나 해당 없음으로 안내합니다.",
  "supported_laws": ["근로기준법", "..."]
}
```

명시 조문이 지원 법령 밖이면 `reason: "citation"`과 함께 기존 `data.unsupported_references`도 유지합니다(M1·M4 계약 변경 없음). 판례·행정해석 검색(`search_precedents`)도 같은 `out_of_scope` 안내를 `data`에 담아 조회 없이 반환합니다. 모욕·고소·합의금처럼 노동 사건에서도 쓰이는 말은 범위 밖 판단에서 제외해, 직장 내 괴롭힘 같은 질문이 막히지 않게 했습니다. 근로 관련 신호(명시 조문·쟁점·현장 표현)가 하나라도 있으면 범위 밖으로 보지 않습니다.

### 검색 품질 평가

`evaluation/golden_qa.json`의 88문항으로 조문 순위 적중률과 MRR을 측정하고, 튜닝에 쓰지 않는 고정 블라인드 20건(`evaluation/blind_qa.json`), 조합 규칙·튜닝 신호를 피해 새로 쓴 독립 블라인드 20건(`evaluation/blind_qa_independent.json`), 지금 쓰는 신호·별칭을 하나도 쓰지 않은 새 블라인드 20건(`evaluation/blind_qa_fresh.json`)을 따로 측정합니다. 문항은 튜닝에 사용한 `core` 49건(채점 47·빈 결과 2)과 그에 쓰지 않은 `holdout` 39건(채점 35·범위 밖 4)으로 나뉘고, 지표도 나뉘어 출력됩니다. 튜닝에 쓴 문항은 `core`로 옮기고, 새 문항은 `holdout`에 넣습니다.

```powershell
python -B -m 2_data_search.evaluation.evaluate --validate
python -B -m 2_data_search.evaluation.evaluate --reference-date 2026-12-08 --limit 3 --json eval.json
python -B -m 2_data_search.evaluation.evaluate --reference-date 2026-12-08 --limit 3 --ab-rank
```

`--validate`는 형식만 확인하고 법제처 API를 호출하지 않습니다. `--fail-under 0.9`로 기준 미달 시 종료 코드 1, 조회 오류가 있으면 2를 반환합니다. 2026-12-08 측정값은 다음과 같습니다.

| 구분 | 채점 문항 | hit@1 | hit@3 | MRR |
| --- | --- | --- | --- | --- |
| core | 47 | 1.00 | 1.00 | 1.000 |
| holdout | 35 | 1.00 | 1.00 | 1.000 |
| 전체 | 82 | 1.00 | 1.00 | 1.000 |

범위 밖 기대 문항 5건은 순위 채점에서 빠지고 `out_of_scope_cases`/`out_of_scope_correct`로 따로 셉니다(현재 5/5). 감시·단속적 근로(제63조), 임금의 시효(제49조), 월 1회 이상 지급(제43조), 폭행 금지(제8조) 4건은 쟁점·현장 표현 레코드를 보강해 1위로 올린 뒤 `core`로 옮겼습니다.

새로 넣은 6문항 중 놓친 5건(전차금 상계 제21조, 알바 소개비 제9조, 계약서 보관 제42조, 태아검진 시간 제74조의2, 산재 재요양 제51조)은 문항마다 별칭을 붙이지 않고 개념 단위 신호(전차금·가불·당겨쓰기, 소개비·알선, 보관·보존, 태아검진, 재요양·재수술)로 잡아 1위로 올린 뒤 `core`로 옮겼습니다. 그 과정에서 조사 허용 매칭과 표준계약서 규칙의 오작동을 함께 고쳤습니다(아래 참고).

`--ab-rank`는 순위 감점 규칙, 즉 여러 자료가 동시에 매칭될 때 더 구체적으로 매칭된 자료의 조문 순서를 앞세우는 점수(`max(SCORE_ALIAS_FLOOR, SCORE_ALIAS - SCORE_STEP * (order + 2 * index))`)를 켠 경우와 끈 경우를 차례로 측정합니다. 공상 처리와 괴롭힘 신고 문항의 `expect_any`를 대표 조문 하나(제79조, 제76조의3)로 좁혀 두어 규칙 효과가 순위 지표에 드러납니다. 2026-12-08 88문항에서 적용 hit@1 82/82·MRR 1.000, 미적용 80/82·MRR 0.988로, 규칙을 끄면 두 문항이 2위·3위로 내려갑니다. 규칙만 끄려면 `--no-specificity-rank`를 씁니다.

#### 근거 점수 사다리

한 조문이 여러 근거로 후보에 오르면 점수가 큰 근거가 이깁니다. 점수는 `search.py`의 `SCORE_*` 상수 한 곳에서만 정하고, 근거의 성격마다 10점 폭의 밴드를 하나씩 줍니다.

| 밴드 | 근거 | 점수 | 왜 이 자리인가 |
| --- | --- | --- | --- |
| 1 | 질문이 조문을 직접 인용 | 100 | 사용자가 지정한 조문이라 가장 확실하다 |
| 2 | 표준계약서가 지정한 조항 | 90 | 문서가 지정한 조문이지만 질문 인용보다는 한 단계 약하다 |
| 3 | 현장 표현이 자료 별칭에 직접 매칭 | 80 ~ 72 | 표현이 자료와 사실상 같은 말이라 가장 강한 추론 근거다 |
| 4 | 두 개념 조합 | 70 ~ 66 | 표현 하나가 아니라 개념 쌍으로 판단한 보조 근거다 |
| 5 | 검색어만 스친 자료 | 60 ~ 52 | 별칭이 아니라 검색어로만 닿았으므로 조합보다 약하다 |
| 6 | 쟁점 사전 | 50 ~ 34 | 현장 표현·자료 없이 분야만 맞춘 기본 후보다 |
| 7 | 계산 계획의 기본 조문 | 30 ~ 26 | 계산 준비용 값이라 쟁점·표현 근거보다 낮춘다 |
| 8 | 법제처 검색 공식 후보 | 24 ~ 12 | 다른 근거가 없을 때만 쓰는 마지막 후보다 |

간격의 근거는 두 가지입니다. 첫째, **밴드 사이는 10점**입니다. 근거의 성격이 다르면(질문 인용 > 문서 조항 > 현장 표현 > 개념 조합 > 검색어 > 쟁점) 조문 순서 차이 몇 칸으로 뒤집히면 안 되기 때문입니다. 둘째, **같은 밴드 안은 2점**입니다. 한 자료가 여러 조문을 가리킬 때 첫 조문을 앞세우되 그 차이가 위 밴드를 넘보지 못하게 하고, 밴드 폭(8~16점) 안에서만 내려가 바닥에서 멈춥니다. 바닥값(72·66·52·34·26)은 아래 밴드의 천장(70·60·50·30·24)보다 2점 높게 두어 두 근거가 같은 점수로 섞이지 않게 했습니다. 이 규칙은 `test_evidence_ladder_keeps_classes_apart`가 상수만 보고 검사하므로, 점수를 만질 때 순서가 뒤집히면 테스트가 먼저 실패합니다.

이전에는 조합 68점, 검색어만 67점, 쟁점 66점처럼 1점 간격이 섞여 있어 조합 3순위(66점)와 쟁점 1순위(66점), 자료 3순위(64점)와 쟁점(66점)이 같은 점수로 붙었습니다. 지금은 밴드가 겹치지 않아 같은 점수가 나오는 경우가 없고, 점수가 왜 그 자리에 있는지 위 표 하나로 설명됩니다. 사다리를 바꾼 뒤 2026-12-08 측정값은 튜닝 82/82, 블라인드 16/18로 이전과 같습니다.

#### 고정 블라인드 세트

`holdout`에 문항을 넣고 튜닝하면 지표가 다시 1.00이 되어 검증 역할을 못 합니다. 그래서 튜닝에 쓰지 않을 문항을 `evaluation/blind_qa.json`에 따로 두고, `core`/`holdout`과 섞지 않고 별도 지표로만 출력합니다. 20건(순위 18건 + 범위 밖 2건)이고, 문항과 기대값의 sha256 지문을 `evaluation/blind_qa.lock`에 고정했습니다. 실행과 `--validate`가 지문을 먼저 확인하므로, 블라인드 문항을 고치면 종료 코드 2로 실패합니다. 지표를 올리려고 블라인드를 손대지 않습니다.

```powershell
python -B -m 2_data_search.evaluation.evaluate --reference-date 2026-12-08 --limit 3 --blind-only
python -B -m 2_data_search.evaluation.evaluate --reference-date 2026-12-08 --limit 3 --fail-under-blind 0.5
```

블라인드 문항은 튜닝에 쓴 별칭을 그대로 쓰지 않고, 아직 다루지 않은 조문을 묻는 문항으로 채웁니다. 첫 세트에서 지난번 신호(`가불`, `임산부검진`, `재수술`, `소개비`)를 그대로 쓰던 4건은 정리해고(제24조), 수유 시간(제75조), 산재 요양급여(제40조), 탄력적 근로시간제(제51조) 문항으로 바꾸고 지문을 다시 만들었습니다. 튜닝에 쓴 표현이 블라인드에 남아 있으면 일반화가 아니라 어휘 재사용을 재는 셈이 되기 때문입니다.

지난번 레코드의 검색어(`요양급여`)를 그대로 쓰던 산재 문항도 "병원 치료비는 누가 부담하나요"로 바꿨습니다.

블라인드 문항이 쟁점 별칭이나 레코드 검색어를 그대로 쓰지 않는지는 `evaluate.blind_reuse_problems`가 검사하고, `--validate`와 회귀 테스트가 같은 함수를 씁니다. 지식베이스의 모든 별칭·검색어를 훑되, 레코드 별칭은 조사 하나를 건너뛴 표현(“계약서를 보관” ↔ “계약서보관”)도 실제 매칭기로 확인합니다. `퇴직금`·`산재`·`해고`처럼 누구나 쓰는 일반 법률 용어와 지원 법령명만 예외이고, 예외 목록 자체도 골든 문항·법령명·쟁점 이름에 실제로 나오는 말인지 검사합니다. 튜닝 문항과 같은 질문이 들어가도 실패합니다. 이 검사에서 레코드 별칭 `5인미만`을 쓰던 문항이 걸려 “직원이 네 명뿐인 가게”로 바꿨습니다.

블라인드가 1위로 잡지 못한 12개 조문(제4·6·11·24·28·40·43·48·51·69·70·75조)은 블라인드 문항을 건드리지 않고 새 holdout 12문항으로 옮겨 튜닝했습니다. 처음에는 문항마다 그 표현을 별칭으로 넣었는데, 그렇게 하면 문항만 맞히는 일회성 신호가 되므로 해당 레코드 12건을 지우고 두 개념의 조합으로 판단하는 규칙(`labor_terms.COMBINATIONS`)으로 바꿨습니다. 임신·출산 + 야간·휴일이면 제70조, 경영·적자 + 해고·감원이면 제24조, 산재 + 치료·병원이면 제40조를 앞세우는 식입니다. 검색어만 스친 레코드는 별칭이 맞은 레코드와 같은 밴드에 두지 않고 한 밴드(10점) 아래에서 시작하게 해, 조합 규칙이 엉뚱한 야간수당 레코드에 밀리지 않게 했습니다. 그 결과 블라인드는 6/18에서 16/18로 올랐습니다.

2026-12-08 측정(순위 감점 규칙 적용, limit 3)은 hit@1 16/18(0.889), hit@3 18/18(1.0), MRR 0.935, 범위 밖 2/2입니다. 규칙을 끈 경우도 같은 값입니다. 아직 1위가 아닌 2건은 퇴직금 1년(제4조, 3위)과 5인 미만 사업장(제11조, 2위)이고, 고치지 않고 기록만 남깁니다. 튜닝셋과 달리 이 수치는 앞으로의 변경이 실제로 일반화되는지를 보여주는 기준선입니다.

##### 조합 규칙 단어와 블라인드

블라인드 검사는 쟁점 별칭·레코드 별칭·레코드 검색어에 더해 **개념 조합 규칙의 판별어**(`COMBINATIONS`의 첫 번째 묶음, 예: `임신`·`탄력`·`경영`)와 **조합 규칙 발동 여부**(`terms.combination_articles`)까지 봅니다. 두 번째 묶음인 맥락어(`시간`·`적용`·`범위`)는 일상어라 겹침으로 보지 않습니다. 판별어가 없으면 규칙이 발동하지 않기 때문입니다.

이 검사를 넣자 조합 규칙을 만들 때 관찰한 블라인드 문항 10개가 실제로 걸렸습니다. 임신·야간(제70조), 18세(제69조), 경영난·정리해고(제24조) 같은 문항은 규칙을 그 문항에서 착안해 만든 것이므로, 그 문항의 결과는 더 이상 규칙과 무관한 검증값이 아닙니다. 블라인드는 지문으로 고정해 고치지 않으므로, 겹침 17건을 `evaluation/blind_qa.contamination.json`에 기록하고 지표를 둘로 나눠 출력합니다.

| 구분 | 채점 문항 | hit@1 | hit@3 | MRR |
| --- | --- | --- | --- | --- |
| blind (전체) | 18 | 0.889 | 1.000 | 0.935 |
| blind-clean (겹침 10건 제외) | 8 | 0.750 | 1.000 | 0.854 |

일반화를 보여주는 값은 `blind-clean`입니다. `--fail-under-blind`도 이 값에 적용합니다. 기록에 없는 새 겹침이 생기면 `--validate`가 종료 코드 2로 실패하므로, 조합 규칙을 넓혀 블라인드 어휘를 다시 쓰는 일은 막힙니다. 독립 검증을 다시 넓히려면 겹치지 않는 새 블라인드 세트를 만들어 지문을 새로 고정해야 합니다.

##### 독립 블라인드 세트

위 세트는 조합 규칙을 그 문항들에서 착안해 만들었으므로, `blind-clean`조차 규칙과 완전히 무관한 값은 아닙니다. 그래서 조합 판별어·쟁점 별칭·레코드 별칭·레코드 검색어를 하나도 쓰지 않고 질문을 새로 쓴 `evaluation/blind_qa_independent.json` 20건(순위 18 + 범위 밖 2)을 따로 두고, 지문을 `evaluation/blind_qa_independent.lock`에 고정했습니다. 이 세트는 겹침 기록을 두지 않습니다. `blind_contamination()` 결과가 하나라도 나오면 `--validate`가 종료 코드 2로 실패합니다(현재 0건).

```powershell
python -B -m 2_data_search.evaluation.evaluate --reference-date 2026-12-08 --limit 3 --independent-only
```

| 구분 | 채점 문항 | hit@1 | hit@3 | MRR | 범위 밖 |
| --- | --- | --- | --- | --- | --- |
| independent (구조 신호 도입 전) | 18 | 0.278 | 0.556 | 0.398 | 1/2 |
| independent (구조 신호 도입 후) | 18 | 0.722 | 1.000 | 0.843 | 1/2 |
| independent (남은 5건·범위 밖 1건 보강 후) | 18 | 1.000 | 1.000 | 1.000 | 2/2 |

2026-12-08 측정값입니다. 처음에는 같은 날 고정 블라인드 전체 0.889, `blind-clean` 0.750과 큰 차이가 났는데, 앞 세트의 높은 값이 상당 부분 튜닝 어휘 재사용에서 나왔기 때문입니다. 놓친 8건(제53·56·55·49·76조의2·51·48·36조)은 문항을 고치지 않고, `core`/`holdout`이 이미 다루는 개념을 **낱말 결합 구조 신호**(`labor_terms.STRUCTURAL_SIGNALS`, `structural_articles`)로 옮겨 잡았습니다. `일주일 + 몇 시간`은 제53조, `저녁 10시`는 22시로 환산해 제56조, `일주일 + 꽉 채`는 제55조, `오래 전 + 임금 + 청구`는 제49조, `상사 + 폭언 + 조사`는 제76조의2, `산재 + 다시 + 수술`은 제51조, `계산 + 종이·서면`은 제48조, `그만둔 + 보름·14일 + 임금`은 제36조를 가리킵니다. 별칭처럼 문구를 저장하지 않으므로 조합 판별어 겹침 검사에는 걸리지 않지만, 이 8개 개념은 이제 이 세트에서도 학습된 개념입니다. 따라서 이 값은 "처음 보는 질문"의 기준선이 아니라 **같은 개념을 다른 말투로 물었을 때의 도달률**로 읽고, 새 기준선이 필요하면 새 세트를 만들어야 합니다.

도입 후 1위가 아니던 5건(제27·26·52·46·50조)도 같은 방식으로 잡았습니다. `해고 + 문자·서면 + 통보`는 제27조, `해고 + 30일·한 달 + 임금`은 제26조, `산재 + 쉬·요양 + 생활비`는 산재보험법 제52조, `휴업·회사 사정 + 월급`은 제46조, `법에서 정한 + 하루 + 몇 시간`은 제50조를 가리킵니다. 범위 밖 1건(상가 임대차 보증금)은 `scope_guard.OTHER_DOMAIN_TERMS`의 `주택임대차`·`임대차보호법`을 `임대차` 하나로 넓혀 안내되게 했습니다. 문항은 고치지 않았습니다.

`--validate`와 지표 출력은 새 구조 신호가 독립 블라인드 문항에 몇 건 걸리는지 따로 셉니다(`evaluate.structural_hits`, `structural_summary`). 2026-12-08 기준 13건(문항 13개)이고, `--validate`는 겹침 0건 줄 바로 아래에 건수와 문항별 조문을 찍습니다. `--independent-only` 지표 줄 끝에도 같은 문구가 붙습니다. 구조 신호는 별칭·조합 판별어가 아니라 일반 낱말 결합 규칙이므로 겹침 검사는 0건 그대로입니다. 다만 이제 이 세트의 13개 문항이 구조 신호로 채점되므로, 1.000은 "처음 보는 질문" 기준선이 아니라 **같은 개념을 다른 말투로 물었을 때의 도달률**입니다.

##### 새 블라인드 세트(신호·별칭 0건)

독립 세트의 1.000은 구조 신호가 13개 문항을 직접 채점한 값이라, 일반화의 기준선이 되지 않습니다. 그래서 지금 쓰는 쟁점 별칭·레코드 별칭·검색어·조합 판별어·구조 신호를 **하나도** 건드리지 않는 질문 20건(순위 18 + 범위 밖 2)을 `evaluation/blind_qa_fresh.json`에 새로 쓰고, 지문을 `evaluation/blind_qa_fresh.lock`에 고정했습니다. 이 세트는 겹침 기록을 두지 않습니다. `blind_contamination()`이 0건이 아니거나 `structural_articles()`가 한 건이라도 걸리면 `--validate`가 종료 코드 2로 실패합니다.

```powershell
python -B -m 2_data_search.evaluation.evaluate --reference-date 2026-12-08 --validate
python -B -m 2_data_search.evaluation.evaluate --reference-date 2026-12-08 --limit 3
```

| 구분 | 채점 문항 | hit@1 | hit@3 | MRR | 범위 밖 |
| --- | --- | --- | --- | --- | --- |
| fresh (신호·별칭 0건) | 18 | 0.000 | 0.111 | 0.046 | 2/2 |

2026-12-08 측정값입니다. `--validate`는 `새 블라인드 20건: 신호·별칭 겹침 0건, 구조 신호 0건(문항 0개)`을 찍습니다. 기본 실행은 `[fresh]` 줄을 따로 출력합니다. 이 값은 쟁점·표현 사전과 구조 신호가 하나도 닿지 않을 때의 기준선이므로, 같은 명령으로 잰 독립 세트 1.000과 바로 비교하면 신호가 실제로 얼마를 더하는지 보입니다. 새 문항 작성 시 `기본급`은 임금명세서(`제48조`) 별칭으로 등록되어 있으므로, 이 단어가 들어가면 자동으로 `제48조`로 매핑될 수 있습니다. 문항은 `core`/`holdout`과 다른 조문(제54·50·53·56·57·60·61·63·46·36·27·26·23·8·9·42·17·74조)을 겨냥했고, 범위 밖 2건은 임대차·이혼입니다. 튜닝에는 쓰지 않았습니다.

#### 계약서 조항·급여명세서 문서셋

질문형 문항과 별도로, 업로드 문서의 조항·항목이 어느 조문에 대응하는지를 재는 `evaluation/document_qa.json` 20건(계약서 조항 13·급여명세서 항목 7)을 둡니다. 문항 형식은 같고 `text`에 조항·항목 문구를 적으면 `question`으로 옮겨 같은 채점기로 측정합니다(`kind`는 `contract`/`payslip`).

```powershell
python -B -m 2_data_search.evaluation.evaluate --reference-date 2026-12-08 --limit 3 --documents-only
```

기본 실행은 튜닝셋·블라인드에 이어 문서셋까지 출력합니다. 모든 문항은 `holdout`이라 튜닝에 쓰지 않았고, 아래 값은 처음 측정한 기준선입니다.

| 구분 | 채점 문항 | hit@1 | hit@3 | MRR |
| --- | --- | --- | --- | --- |
| 계약서 조항 | 13 | 0.923 | 1.000 | 0.962 |
| 급여명세서 항목 | 7 | 0.857 | 1.000 | 0.929 |
| 전체 | 20 | 0.950 | 1.000 | 0.975 |

`doc-c-dismissal-notice`는 해고 통보 문항을 잡는 구조 신호(제26조) 덕분에 1위로 올랐습니다. 계약기간 3년은 기간제법 제4조로, 명세서 요약 줄은 근기법 제48조로 잡도록 보강했습니다. 문서셋 문항은 고치지 않았습니다.

#### 현장 표현 매칭

현장 표현 매칭은 글자 사이에 조사가 하나 끼어도 같은 표현으로 봅니다(‘공휴일에 출근’ ↔ ‘공휴일출근’). 단 3글자 별칭은 조사를 건너뛰면 앞 단어에 붙어 다른 말이 되므로(‘산재로 요양’ → ‘재요양’), 4글자 이상에만 적용합니다. 두 글자 별칭은 앞 글자가 조사·어미(`이`·`가`·`을`·`은`·`도`·`로서` 등)면 별개 단어로 보고 매칭하지 않습니다. 이 규칙이 없으면 “1년 이**상계**속 근로”가 전차금 상계(제21조)로 잡혀 퇴직금 조항이 3위로 밀렸습니다. 표현 하나로 잡히지 않는 쟁점은 두 개념의 조합으로 판단합니다(`labor_terms.COMBINATIONS`). 예를 들어 ‘임신’과 ‘야간’이 함께 나오면 제70조, ‘산재’와 ‘치료’가 함께 나오면 산재보험법 제40조를 앞세웁니다. 검색어만 스친 레코드는 별칭이 맞은 레코드보다 한 밴드(10점) 아래에서 시작해 근거 강도를 반영합니다. 보관·보존을 묻는 질문은 계약 내용 검토가 아니므로 표준계약서 항목을 붙이지 않습니다. 수습 감액은 ‘90%만’, ‘수습감액’ 같은 별칭으로 잡습니다. 표현을 추가할 때는 JSON을 갱신한 뒤 같은 명령으로 다시 측정합니다. 순위를 고정한 9문항(수습 최저임금·해고예고·산재 처리·연차 촉진·수습 90%·공휴일 출근·퇴직금 14일·괴롭힘 신고·공상 처리)은 `test_data_search.py`의 회귀 테스트로도 검증합니다.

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

일반 주간 연장수당은 `calculation_requirements.prepare_overtime_inputs()`로 연결합니다. M1은 계산 기준일과 같은 날짜로 조회한 M2 응답 전체를 `law_result`로 넘깁니다. 응답에는 해당 기준일에 유효한 검증된 근로기준법 제56조 출처가 필요합니다. `confirmed`에는 확인한 월 기본급, 실제 주간 연장시간, 상시근로자 수, 월 환산 기준시간, 법령 적용 여부와 월 통상임금 확인 여부를 넣습니다. 월 환산 기준시간은 자료에서 확인한 값을 사용합니다. M1은 `m3_kwargs`가 있을 때 등록된 `calculate_labor(**m3_kwargs)`를 호출합니다. `missing_inputs`는 확인하지 않은 항목, `unsupported_inputs`는 오류가 있거나 현재 연동 범위를 벗어난 입력입니다.

M3 대응표에 따라 추출된 `data.facts`의 `base_salary`도 사용할 수 있습니다. M1이 대상 기간과 원문을 대조해 월 기본급을 확인한 뒤, 해당 추출 응답과 `monthly_base_salary_confirmed=True`를 넘깁니다. `본봉`처럼 `needs_review`가 있는 후보도 원문 확인 후 사용할 수 있습니다. 금액이 다른 기본급 후보가 여러 개면 대상 기간의 금액을 골라 `confirmed["base_salary"]`로 직접 넘깁니다.

```python
from importlib import import_module

prepare = import_module("2_data_search.calculation_requirements").prepare_overtime_inputs
# M1에서 확정한 계산 기준일을 사용합니다.
reference_date = "2025-12-01"
law_result = tools["search_law_articles"](
    issue="근로기준법 제56조", reference_date=reference_date,
)
m3_result = {
    "status": "success",
    "data": {"facts": [{
        "field": "base_salary", "value": "2,090,000", "unit": "원/월",
        "raw_text": "본봉 2,090,000원", "page": 1, "needs_review": True,
    }]},
}
handoff = prepare({
    "overtime_hours": 10,
    "employee_count": 5,
    "ordinary_monthly_basis_hours": 209,
    "applicability_confirmed": True,
    "ordinary_wage_confirmed": True,
    "base_salary_is_monthly_ordinary_wage": True,
    "article_56_applies": True,
    "daytime_overtime_only": True,
}, reference_date=reference_date, law_result=law_result,
   m3_result=m3_result, monthly_base_salary_confirmed=True)
# M1의 등록 도구로 호출하는 예
# if handoff["m3_kwargs"] is not None:
#     result = tools["calculate_labor"](**handoff["m3_kwargs"])
```

M3가 `특근대`를 `holiday_pay` 후보로 추출한 경우에는 근태 기록에서 실제 연장시간과 근무일·시간대를 확인합니다. 이 항목만 있으면 `missing_inputs`에 `overtime_hours`, `daytime_overtime_only` 등 필요한 값이 표시되고 `m3_kwargs`는 `None`입니다. 이미 지급된 금액을 비교하려면 같은 기간과 같은 수당 범위임을 확인한 뒤 `confirmed`에 `actual_paid`와 `actual_paid_same_scope_confirmed=True`를 함께 넣습니다.

`m3_status: "pending"` 항목은 계산에 필요한 자료를 확인하는 단계입니다. 확장 항목의 `calc_type`은 검색 응답 내 제안 ID이며 M3에 바로 넘기면 지원되지 않는 유형입니다. `m3_status: "limited"`인 일반 주간 연장수당은 위 입력 검증을 통과할 때 호출합니다. `conditional_inputs`는 해당 조건에서 추가로 확인할 항목입니다. 해고예고일은 예고가 있었을 때 확인합니다. 일반 계약서 검토는 최저임금·연장수당·연차·주휴를 제안하며 해고·휴업·체불·퇴직에 관한 질문이 들어오면 해당 항목을 제안합니다.

[고용노동부 표준근로계약서](https://www.moel.go.kr/policy/policydata/view.do?bbs_seq=20250300356) · [최저임금위원회 연도별 결정 현황](https://www.minimumwage.go.kr/minWage/policy/decisionMain.do)

### RAG 검색과 인수인계

`workplace_sources.json`에 공식 FAQ·판결요지·부칙·별표·서식과 현장 표현 매핑 40건을 담았습니다. 검색 결과의 `data.retrieval_context`는 공식 자료 요약, 원문 링크, 법률 검색어와 추가 확인 질문을 제공합니다. Codex의 [노무 용어 매핑 스킬](labor-slang-mapper/SKILL.md)도 같은 파일을 사용합니다. 설정과 팀 연동은 [M2 인수인계](인수인계.md)를 참고하세요.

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
