# M3: PDF 페이지별 텍스트 추출

## 이번 구현 범위

로컬 PDF를 읽고 `page`, `raw_text`를 반환합니다. 텍스트가 없는 페이지는
한국어 OCR로 인식합니다. 파일을 수정하거나 외부 서버·LLM에 전송하지 않습니다.
법령 비교·임금 항목 구조화·계산은 아직 없습니다.
공통 파일과 다른 담당 폴더는 수정하지 않습니다.

## 설치 및 실행 (저장소 루트, PowerShell)

Python이 설치된 환경에서 다음을 실행합니다.

```powershell
python -m venv 3_analytics/.venv
3_analytics/.venv/Scripts/python.exe -m pip install -r 3_analytics/requirements.txt
3_analytics/.venv/Scripts/python.exe 3_analytics/extract.py "C:/문서/근로계약서.pdf"
3_analytics/.venv/Scripts/python.exe 3_analytics/extract.py "C:/문서/근로계약서.pdf" --no-ocr
3_analytics/.venv/Scripts/python.exe 3_analytics/extract.py "C:/문서/근로계약서.pdf" --force-ocr
3_analytics/.venv/Scripts/python.exe -m pytest -q -p no:cacheprovider 3_analytics/tests
3_analytics/.venv/Scripts/python.exe -m compileall -q 3_analytics/extract.py 3_analytics/tests
```

## 코드 순서

1. `PdfInput`: 입력 경로를 Pydantic으로 검사합니다.
2. `_check_file`: 확장자, 파일 존재, 20MB 상한, PDF 헤더를 검사합니다.
3. `PyPDFLoader(..., mode="page").load()`: 페이지별 텍스트를 읽습니다.
4. `PdfPage`: 1부터 시작하는 페이지 번호와 추출 원문을 연결합니다.
   공백 정리로 원문을 바꾸지 않으며, 빈 페이지도 삭제하지 않습니다.
5. `PdfData`: 파일명, 전체 페이지 수, 페이지 목록을 묶습니다.
6. `ExtractionResult`: 팀 공통 응답 필드를 가진 결과 모델입니다.
7. `main`: 명령행 인자를 받아 결과를 UTF-8 JSON으로 표시합니다.

일부 페이지가 비어 있으면 `success`와 `missing_inputs`를 함께 반환합니다.
OCR 후에도 전체 텍스트가 비어 있으면 `empty`입니다. OCR 실행 실패는
`error`로 반환하며, 이미 읽은 페이지는 `data`에 보존합니다.
진짜 공백 페이지도 OCR 결과가 비어 있을 수 있습니다.

## OCR 처리 순서 (`ocr.py`)

1. 기존 PDF 텍스트가 있으면 그대로 사용합니다.
2. 빈 페이지를 `pypdfium2`로 약 200 DPI 이미지로 렌더링합니다.
   긴 변은 최대 3000픽셀로 제한하며 이미지는 디스크에 저장하지 않습니다.
3. RapidOCR의 PP-OCRv5 한국어 모델을 ONNX Runtime CPU로 실행합니다.
4. 인식된 줄을 개행으로 연결하고 페이지별 평균 인식 점수를 반환합니다.
5. `extraction_method`가 `ocr`이면 반드시 원본과 대조해야 합니다.
   `ocr_confidence`는 인식 점수의 평균이지 정확도 보증이나 법적 신뢰도가 아닙니다.

첫 OCR 실행 시 공개 모델을 인터넷에서 `3_analytics/.ocr_models/`로 내려받습니다.
이후에는 로컬 모델을 재사용하며 PDF나 이미지를 외부로 보내지 않습니다.
모델·가상환경은 담당 폴더의 `.gitignore`로 Git에서 제외합니다.
Tesseract·Poppler·API 키는 필요하지 않습니다.

`--no-ocr`는 OCR을 끄고, `--force-ocr`는 모든 페이지를 이미지로 다시 읽습니다.
일부 글자만 텍스트인 혼합 페이지는 기본 모드에서 이미지 부분이 누락될 수 있어
이때 `--force-ocr`를 사용할 수 있습니다. 회전·손글씨·흐린 스캔·표 구조 복원은
보장하지 않습니다. 정방향 스캔을 사용하세요. 숫자 줄을 뒤집는 사례가 확인돼
자동 방향 분류는 껐습니다. 금액과 시간은 계산 전 원본 대조가 필요합니다.

실제 한국어 이미지 PDF 통합 테스트 (Windows 맑은 고딕 필요):

```powershell
$env:RUN_OCR_INTEGRATION = "1"
3_analytics/.venv/Scripts/python.exe -B -m pytest -q -p no:cacheprovider --basetemp=3_analytics/.venv/test-tmp 3_analytics/tests
Remove-Item Env:\RUN_OCR_INTEGRATION
```

일반 테스트는 모델 다운로드 없이 OCR 분기·실패 처리를 검증하고,
통합 테스트는 실제 이미지 PDF에서 한국어 제목과 금액을 대조합니다.

## 기술과 참고 코드

- Python 기본 모듈: `pathlib`, `argparse`, `logging`, `typing`.
- `langchain-community`의 `PyPDFLoader`: PDF 로딩.
- `pypdf`: PDF 파싱 및 테스트 PDF 생성.
- `pydantic`: 입력·출력 데이터 검증.
- `pytest`: 실제 PDF 추출·빈 페이지·손상·암호화·크기 초과 검사.
- `rapidocr`, `onnxruntime`: 한국어 이미지 문자 인식 및 CPU 추론.
- `pypdfium2`, `Pillow`: PDF 렌더링과 이미지 처리.
- 강사님 참고: `U2-10-TextEmbedding_FAISS/s5_FAISS_load_document.py`의
  `PyPDFLoader(...).load()`와 페이지 정보 보존 방식.

원문 발췌를 보존하기 위해 강사님 예제의 공백 정리와 빈 페이지 제거는 적용하지 않았습니다.
임베딩·FAISS·OpenAI API·API 키는 이 단계에서 필요하지 않습니다.

## 통합 시 주의

`extract_pdf_pages(file_path)`는 서버 내부의 로컬 경로용 함수입니다.
① 담당이 업로드 파일 ID를 허용된 저장 경로로 변환한 뒤 호출해야 합니다.
아직 `extract_document_facts(file_id)`나 사실 추출 Tool을 구현한 것은 아닙니다.
API는 `result.model_dump(mode="json")`으로 직렬화할 수 있습니다.

원문에는 개인정보가 포함될 수 있습니다. CLI는 요청한 원문을 터미널에 출력하지만
일반 로그에는 기록하지 않습니다. 외부 모델 연동 전 마스킹을 추가해야 합니다.
표의 행·열 순서와 한국어 인코딩 품질은 실제 샘플 문서로 후속 확인해야 합니다.
