"""M3: 로컬 PDF·이미지·DOCX 사실 추출. 법령 판단과 외부 전송은 하지 않는다."""
import argparse
import importlib.util
import json
import logging
import re
import sys
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger(__name__)
MAX_BYTES = 20 * 1024 * 1024
MAX_PAGES = 100


class DocumentInputError(ValueError):
    """입력 원문 없이 사용자에게 표시할 수 있는 파일 검사 오류."""


class Input(BaseModel):
    file_id: str = Field(min_length=1, max_length=200)
    file_path: str | None = None


class Fact(BaseModel):
    field: str
    value: str
    unit: str | None
    raw_text: str
    page: int = Field(ge=1)
    extraction_method: Literal["text", "ocr"]
    needs_review: bool


class DocumentData(BaseModel):
    kind: Literal["contract", "payslip", "unknown"]
    masked: bool = True
    pages: int
    facts: list[Fact]
    # masked는 지원 패턴 처리를 뜻한다. 외부 전송 허가가 아니다.
    privacy_review_required: bool = True
    warnings: list[str]
    contract_review: dict[str, Any] = Field(default_factory=dict)
    payslip_review: dict[str, Any] = Field(default_factory=dict)
    source_format: Literal["pdf", "image", "docx"] = "pdf"
    location_basis: Literal["pdf_page", "image", "docx_block"] = "pdf_page"
    source_locations: list[dict[str, Any]] = Field(default_factory=list)
    reader_backend: str = "pypdf"
    precision_suggestion: dict[str, Any] = Field(default_factory=dict)


class Response(BaseModel):
    """M1 ToolResponse의 5개 키 유지. M3에서 M1을 역방향 import하지 않는다."""
    model_config = ConfigDict(extra="forbid")
    status: Literal["success", "empty", "missing_input", "error"]
    data: DocumentData | dict[str, Any] = Field(default_factory=dict)
    sources: list[dict[str, Any]] = Field(default_factory=list)
    missing_inputs: list[str] = Field(default_factory=list)
    error: str | None = None


NAME = r"(?:근로자|직원명|성명|이름|대표자)(?:\s*\([갑을]\))?(?:\s*[:：]\s*|[ \t]+|\n\s*)([가-힣A-Za-z·]{2,30}(?: [A-Za-z]+){0,3})"
SENSITIVE = (
    (r"(?<!\d)\d{6}\s*[-－]?\s*[1-8]\d{6}(?!\d)", "[주민번호]"),
    (r"(?<!\d)(?:01[016789]|02|0[3-6][1-5])[- .]?\d{3,4}[- .]?\d{4}(?!\d)", "[전화번호]"),
    (r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "[이메일]"),
    (r"((?:계좌번호|계좌|통장번호)\s*[:：]?\s*(?:[가-힣]+은행\s*)?)(\d[\d -]{7,25}\d)", r"\1[계좌번호]"),
    (r"((?:주소|거주지)\s*[:：]\s*)[^\n]+", r"\1[주소]"),
    (r"((?:사원번호|직원번호)\s*[:：]?\s*)[A-Za-z0-9_-]+", r"\1[사원번호]"),
    (r"(생년월일\s*[:：]?\s*)\d{4}[-./년 ]+\d{1,2}[-./월 ]+\d{1,2}일?", r"\1[생년월일]"),
)
MONEY = r"(?P<value>(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*(?P<scale>만)?\s*원"
TIME = r"(?P<value>(?:[01]?\d|2[0-3]):[0-5]\d\s*[~∼〜–-]\s*(?:[01]?\d|2[0-3]):[0-5]\d)(?!\d)"
# field -> (라벨, 값 패턴, 단위). 추출 항목은 이곳에서만 확장한다.
RULES = {
    "monthly_salary": (r"월급|월\s*급여", MONEY, "원/월"),
    "base_salary": (r"기본급", MONEY, "원"),
    "hourly_wage": (r"시급", MONEY, "원/시간"),
    "overtime_pay": (r"연장(?:근로)?수당", MONEY, "원"),
    "night_pay": (r"야간(?:근로)?수당", MONEY, "원"),
    "holiday_pay": (r"휴일(?:근로)?수당", MONEY, "원"),
    "deductions": (r"공제합계|총공제액", MONEY, "원"),
    "net_pay": (r"실지급액|차인지급액", MONEY, "원"),
    "work_hours": (r"근무시간|근로시간|출퇴근시간", TIME, None),
    "break_time": (r"휴게시간", TIME, None),
    "break_minutes": (r"휴게시간", r"(?P<value>\d+)\s*분", "분"),
    "payment_period": (r"귀속월|급여기간", r"(?P<value>\d{4}[-./년]\s*\d{1,2}월?)(?!\d)", None),
    "contract_period": (r"계약기간", r"(?P<value>\d{4}-\d{2}-\d{2}\s*[~∼]\s*\d{4}-\d{2}-\d{2})", None),
}

# ZIP의 라벨 별칭 목록·주변 값 탐색 구조를 참고한 근로 문서 전용 대응표.
# 법적 성격을 확정하지 않는다. 모든 별칭 값은 원문 확인 후 사용한다.
ALIASES = {
    'base_salary': (r'본봉', ''),
    'monthly_salary': (r'월\s*보수', ''),
    'hourly_wage': (r'시간당\s*임금', ''),
    'overtime_pay': (r'잔업\s*(?:수당|대)|연장\s*근무\s*수당', '연장 작업 수당인지 확인'),
    'night_pay': (r'심야\s*(?:수당|대)|야간\s*근무\s*수당', '야간 작업 수당인지 확인'),
    'holiday_pay': (r'특근\s*(?:수당|대)', '특근은 연장·휴일 작업 중 어느 의미인지 확인'),
    'break_time': (r'새참(?:\s*시간)?|쉬는\s*시간', '실제로 자유롭게 쉴 수 있는 휴게시간인지 확인'),
}
ALIAS_NEGATIVE = re.compile(r'미적용|적용\s*(?:하지\s*않|안\s*함)|종전|폐기|예시')


def _mask_pages(texts: list[str]) -> list[str]:
    names = {m.group(1).strip() for text in texts for m in re.finditer(NAME, text)}
    masked = []
    for text in texts:
        for name in sorted(names, key=len, reverse=True):
            text = re.sub(r"(?<![가-힣A-Za-z])" + re.escape(name) + r"(?![가-힣A-Za-z])", "[이름]", text)
        for pattern, replacement in SENSITIVE:
            text = re.sub(pattern, replacement, text)
        # 일반적인 하이픈 계좌번호는 가리되 2026-01-01 같은 날짜는 보존한다.
        text = re.sub(r"(?<!\d)\d{2,6}(?:[-－]\d{2,6}){2,4}(?!\d)",
                      lambda m: "[식별번호]" if len(re.sub(r"\D", "", m.group())) >= 10 else m.group(), text)
        masked.append(text)
    return masked


def _validate_file(path: Path) -> None:
    suffix = path.suffix.lower()
    if suffix not in {".pdf", ".jpg", ".jpeg", ".png", ".docx"} or not path.is_file():
        raise DocumentInputError("로컬 PDF·JPG·JPEG·PNG·DOCX 파일의 경로와 확장자를 확인해 주세요.")
    if path.stat().st_size > MAX_BYTES:
        raise DocumentInputError("20MB 이하의 파일만 지원합니다.")
    if suffix != ".pdf":
        try:
            if suffix == ".docx":
                _format_readers().validate_docx(path)
            else:
                _format_readers().validate_image(path)
        except Exception:
            raise DocumentInputError("문서·이미지 형식, 손상 여부 또는 지원 크기를 확인하세요. 암호화·매크로 문서는 지원하지 않습니다.") from None
        return
    with path.open("rb") as stream:
        if b"%PDF-" not in stream.read(1024):
            raise DocumentInputError("유효한 PDF 파일이 아닙니다.")
    from pypdf import PdfReader

    reader = PdfReader(str(path))
    try:
        if reader.is_encrypted:
            raise DocumentInputError("암호화되지 않은 PDF를 사용해 주세요.")
        if len(reader.pages) > MAX_PAGES:
            raise DocumentInputError("100쪽 이하의 PDF만 지원합니다.")
    finally:
        reader.close()


def _read_pages(path: Path) -> tuple[list[str], list[str], list[str]]:
    from langchain_community.document_loaders import PyPDFLoader

    texts, methods, failures = [], [], []
    for number, document in enumerate(PyPDFLoader(str(path), mode="page").load(), 1):
        text, method = document.page_content, "text"
        if not text.strip():
            method = "ocr"
            try:
                text = _ocr_page(path, number)
            except Exception as exc:
                logger.warning("OCR 실패: page=%d type=%s", number, type(exc).__name__)
                failures.append(f"{number}쪽 OCR 실행 실패: 설치·모델 다운로드·페이지 상태 확인 필요")
        texts.append(text)
        methods.append(method)
    return texts, methods, failures


def _ocr_module():
    return _format_readers()


def _ocr_page(path: Path, number: int) -> str:
    return _ocr_module().recognize_page(path, number)


@lru_cache(maxsize=1)
def _format_readers():
    spec = importlib.util.spec_from_file_location("m3_document_readers", Path(__file__).with_name("document_readers.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@lru_cache(maxsize=1)
def _granite_module():
    spec = importlib.util.spec_from_file_location("m3_granite_reader", Path(__file__).with_name("granite_reader.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _read_document(path, backend="rapidocr"):
    suffix = path.suffix.lower()
    if backend not in {"rapidocr", "granite"}:
        raise ValueError("지원하지 않는 분석 엔진입니다.")
    if suffix == ".docx":
        texts, methods, failures, locations = _format_readers().read_docx(path)
        return texts, methods, failures, "docx", "docx_block", locations, "native_docx"
    if backend == "granite":
        module = _granite_module()
        return module.read_pdf(path) if suffix == ".pdf" else module.read_image(path)
    if suffix == ".pdf":
        texts, methods, failures = _read_pages(path)
        positions = [_ocr_position(text, page, 'pdf_page') for page, text in enumerate(texts, 1)
                     if hasattr(text, 'ocr_tokens')]
        return texts, methods, failures, "pdf", "pdf_page", positions, "pypdf_rapidocr"
    failures, text = [], ""
    try:
        text = _ocr_module().recognize_image(path)
    except Exception as exc:
        logger.warning("이미지 OCR 실패: type=%s", type(exc).__name__)
        failures.append("이미지 OCR 실행 실패: 설치·모델·이미지 상태 확인 필요")
    return [text], ["ocr"], failures, "image", "image", [_ocr_position(text,1,'image')], "rapidocr"


def _ocr_position(text, page, kind):
    return {'page':page, 'kind':kind, 'coordinate_basis':'rendered_image_pixels_top_left',
        'image_size':getattr(text,'image_size',None), 'ocr_tokens':getattr(text,'ocr_tokens',[])}


def _classify(texts: list[str]) -> str:
    text = re.sub(r"\s+", "", "\n".join(texts))
    contract = "근로계약" in text
    payslip = any(s in text for s in ("급여명세", "급여 명세", "임금명세", "임금 명세"))
    return "contract" if contract and not payslip else "payslip" if payslip and not contract else "unknown"


@lru_cache(maxsize=1)
def _document_checker():
    spec=importlib.util.spec_from_file_location('m3_document_check',Path(__file__).with_name('document_check.py'))
    module=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _value(match, field: str) -> str:
    from datetime import date

    value = match.group("value")
    if "scale" in match.re.groupindex:
        value = format(Decimal(value.replace(",", "")) * (10000 if match.group("scale") else 1), "f")
    if field == "payment_period":
        year, month = re.findall(r"\d+", value)
        date(int(year), int(month), 1)
    if field == "contract_period":
        start, end = re.findall(r"\d{4}-\d{2}-\d{2}", value)
        if date.fromisoformat(start) > date.fromisoformat(end):
            raise ValueError("역전된 계약 기간")
    return value


def _collect_facts(texts: list[str], methods: list[str]):
    facts = []
    for number, (text, method) in enumerate(zip(texts, methods), 1):
        for field, (label, pattern, unit) in RULES.items():
            for match in re.finditer(r"(?:" + label + r")\s*[:：]?\s*" + pattern, text):
                try:
                    value = _value(match, field)
                except ValueError:
                    continue  # 잘못된 날짜는 사실로 채택하지 않는다.
                facts.append(Fact(field=field, value=value, unit=unit,
                                  raw_text=match.group(), page=number,
                                  extraction_method=method, needs_review=method == "ocr"))
    return _merge_alias_facts(facts, texts, methods)


def _merge_alias_facts(facts, texts, methods):
    warnings, added_fields = [], set()
    keys = {(f.field, f.value, f.unit, f.page) for f in facts}
    for page, (text, method) in enumerate(zip(texts, methods), 1):
        for field, (label, reason) in ALIASES.items():
            _, pattern, unit = RULES[field]
            expression = r'(?<![가-힣A-Za-z])(?P<label>' + label + r')(?![가-힣A-Za-z])\s*[:：|]?\s*' + pattern
            for match in re.finditer(expression, text):
                # 값 뒤의 같은 행도 확인하되 다음 행의 다른 약정을 섞지 않는다.
                start = text.rfind('\n', 0, match.start()) + 1
                end = text.find('\n', match.end())
                context = text[start:end if end >= 0 else len(text)]
                name = re.sub(r'\s+', '', match.group('label'))
                if ALIAS_NEGATIVE.search(context):
                    warnings.append(f'{page}쪽 {field}: {name} 값은 미적용·과거·예시 문맥이 있어 후보에서 제외했습니다.')
                    continue
                value = _value(match, field)
                key = (field, value, unit, page)
                if key not in keys:
                    facts.append(Fact(field=field, value=value, unit=unit, raw_text=match.group(),
                        page=page, extraction_method=method, needs_review=True))
                    keys.add(key)
                    added_fields.add(field)
                note = reason or '동의어를 표준 항목에 연결했습니다. 원문 확인 필요'
                warnings.append(f'{page}쪽 {field}: {name} → {field} 후보. {note}. 자동 계산에 채택하지 마세요.')
    for field in added_fields:
        group = [f for f in facts if f.field == field]
        if len({(f.value, f.unit) for f in group}) > 1:
            for fact in group:
                fact.needs_review = True
            warnings.append(f'{field}: 표준 라벨·동의어에서 여러 값이 발견됐습니다. 적용 기간·문맥을 확인하고 하나를 자동 선택하지 마세요.')
    return facts, list(dict.fromkeys(warnings))


def _facts(texts: list[str], methods: list[str]) -> list[Fact]:
    return _collect_facts(texts, methods)[0]


def _token_rect(token):
    points = token['box']
    return (min(p[0] for p in points), min(p[1] for p in points),
            max(p[0] for p in points), max(p[1] for p in points))


def _same_row(left, right):
    a, b = _token_rect(left), _token_rect(right)
    overlap = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    return overlap >= .5 * max(1, min(a[3]-a[1], b[3]-b[1]))


def _money_labels(text):
    label = text.strip().strip(':：|').strip()
    return [field for field,(rule,pattern,_) in RULES.items() if pattern == MONEY and
        (re.fullmatch(rule,label) or (field in ALIASES and re.fullmatch(ALIASES[field][0],label)))]


def _spatial_facts(facts, locations):
    """OCR 좌표는 연결 근거이며, 인식 점수는 값·법적 의미의 정확도 확률이 아니다."""
    output, warnings = [], []
    for location in locations:
        tokens = location.get('ocr_tokens', [])
        page, links = location['page'], []
        # 원문 토큰 텍스트는 응답에 복제하지 않는다. 공개 위치에는 좌표·점수만 보존한다.
        position = {k:v for k,v in location.items() if k != 'ocr_tokens'}
        if 'ocr_tokens' in location:
            position['ocr_tokens'] = [{k:t.get(k) for k in ('id','box','confidence')} for t in tokens]
        money = [(t, re.fullmatch(MONEY, t['text'].strip())) for t in tokens]
        money = [(t,m) for t,m in money if m]
        headers = [t for t in tokens if re.fullmatch(r'(?:약정|지급)?금액|지급액', re.sub(r'\s+','',t['text']))]
        for token in tokens:
            label = token['text'].strip().strip(':：|').strip()
            fields = _money_labels(label)
            for field in fields:
                rect = _token_rect(token)
                candidates = [(t,m) for t,m in money if _same_row(token,t) and _token_rect(t)[0] >= rect[2]-2]
                if not candidates:
                    continue
                row_text = ' '.join(t['text'] for t in tokens if _same_row(token,t))
                link = {'field':field, 'label_token_id':token['id'], 'needs_review':True,
                    'candidates':[{'value':_value(m,field),'unit':RULES[field][2], 'value_token_id':t['id'],
                        'confidence':t.get('confidence')} for t,m in candidates]}
                if ALIAS_NEGATIVE.search(row_text):
                    link.update(status='excluded', reasons=['미적용·과거·예시 문맥'])
                    links.append(link)
                    warnings.append(f'{page}쪽 {field}: 미적용·과거·예시 문맥으로 좌표 연결을 제외했습니다. 기존 텍스트 후보는 별도 확인하세요.')
                    continue
                # 같은 행에 금액이 여럿이면 명확한 금액 머리글 열에 속하는 하나만 후보로 좁힌다.
                headed = [(t,m) for t,m in candidates if any(
                    _token_rect(h)[3] < rect[1] and
                    _token_rect(h)[0] <= (_token_rect(t)[0]+_token_rect(t)[2])/2 <= _token_rect(h)[2]
                    for h in headers)]
                selected = candidates if len(candidates)==1 else headed
                reasons = []
                if len(selected) != 1:
                    reasons.append('같은 행의 여러 금액 중 열을 확정할 수 없음')
                    link.update(status='needs_review',reasons=reasons)
                    links.append(link)
                    warnings.append(f'{page}쪽 {field}: OCR 표에 여러 금액 후보가 있습니다. 자동 선택하지 않았습니다.')
                    continue
                value_token, match = selected[0]
                if any(_money_labels(t['text']) and _same_row(token,t) and
                        rect[2] <= _token_rect(t)[0] < _token_rect(value_token)[0] for t in tokens):
                    link.update(status='needs_review',reasons=['항목명과 금액 사이에 다른 항목명이 있음'])
                    links.append(link)
                    warnings.append(f'{page}쪽 {field}: 여러 항목명 사이의 금액 연결을 자동 선택하지 않았습니다.')
                    continue
                scores = [token.get('confidence'), value_token.get('confidence')]
                if any(score is None or score < .85 for score in scores):
                    reasons.append('OCR 점수 없음 또는 0.85 미만')
                alias = field in ALIASES and re.fullmatch(ALIASES[field][0],label)
                if alias and ALIASES[field][1]:
                    reasons.append(ALIASES[field][1])
                if len({t['id'] for t in tokens if _same_row(token,t) and _money_labels(t['text'])}) > 1:
                    reasons.append('같은 행에 다른 항목명도 있어 셀 대응 확인 필요')
                value = _value(match,field)
                existing = [f for f in facts if f.field==field and f.page==page]
                if any(f.value!=value for f in existing):
                    reasons.append('기존 텍스트 추출값과 다름; 기존 값 보존')
                    for fact in existing:fact.needs_review=True
                if not any(f.value==value and f.unit==RULES[field][2] for f in existing):
                    facts.append(Fact(field=field,value=value,unit=RULES[field][2],
                        raw_text=label+' | '+value_token['text'].strip(),page=page,
                        extraction_method='ocr',needs_review=True))
                link.update(status='needs_review' if reasons else 'linked',reasons=reasons,
                    value_token_id=value_token['id'],value=value,recognition_confidence=min(scores) if all(s is not None for s in scores) else None)
                links.append(link)
                if reasons:warnings.append(f'{page}쪽 {field}: OCR 좌표 연결 확인 필요 ({"; ".join(reasons)}).')
        if tokens:position['table_links']=links
        output.append(position)
    return facts, output, warnings


def _result(texts: list[str], methods: list[str], failures: list[str], source_format="pdf", location_basis="pdf_page", source_locations=None, reader_backend="pypdf") -> dict[str, Any]:
    masked = _mask_pages(texts)
    facts, alias_warnings = _collect_facts(masked, methods)
    facts, source_locations, spatial_warnings = _spatial_facts(facts, source_locations or [])
    if location_basis == "docx_block":
        for fact in facts:
            fact.needs_review = True  # 표의 키-값 대응과 논리 위치를 원본에서 대조한다.
    location_label = "블록" if location_basis == "docx_block" else "쪽"
    missing = [f"{i}{location_label}의 텍스트 확인 필요" for i, t in enumerate(masked, 1) if not t.strip()]
    kind = _classify(masked)
    if kind == "unknown":
        missing.append("문서 종류 확인: 근로계약서 / 급여명세서 / 기타")
    warnings = ["규칙 기반 추출이며 미추출 항목을 법적 누락으로 판단하지 않습니다.",
                "라벨 없는 이름·주소와 OCR 오인식은 자동 마스킹이 누락될 수 있습니다. 외부 전송 전 확인하세요."]
    warnings.extend(alias_warnings)
    warnings.extend(spatial_warnings)
    if "ocr" in methods:
        warnings.append("OCR 페이지의 금액·시간은 반드시 원본과 대조하세요.")
    if location_basis == "docx_block":
        warnings.append("DOCX의 pages·page는 인쇄 쪽수가 아닌 문단·표 행의 논리 블록 번호입니다. source_locations에서 위치를 확인하세요. 표의 셀 대응·병합은 원본 대조가 필요합니다.")
    if reader_backend == "granite_docling":
        warnings.append("Granite의 raw_text·표·위치는 모델 인식 결과이며 실제 원문 전사·정확도를 보증하지 않습니다. 수치와 구조를 원본 대조하세요.")
    status = "error" if failures else "success" if facts else "empty"
    checker = _document_checker()
    review = checker.check_contract(masked, methods, kind, failures)
    payslip = checker.check_payslip(masked, methods, kind, failures, checker)
    suggestion = checker.suggest_precision(masked,methods,failures,[f.model_dump() for f in facts],
                    source_format,source_locations or []) if reader_backend!='granite_docling' else {}
    return Response(status=status, data=DocumentData(kind=kind, pages=len(texts), facts=facts,
                    warnings=warnings, contract_review=review, payslip_review=payslip, source_format=source_format,
                    location_basis=location_basis, source_locations=source_locations or [], reader_backend=reader_backend,
                    precision_suggestion=suggestion), missing_inputs=missing + failures,
                    error="문서 일부 내용을 읽지 못했습니다. 추가 확인 항목을 확인하세요." if failures else None).model_dump()


def _extract_with_backend(file_id, file_path=None, backend="rapidocr") -> dict[str, Any]:
    """M1이 file_id를 안전한 저장 경로로 변환한 뒤 file_path를 전달한다."""
    try:
        request = Input(file_id=file_id, file_path=file_path)
    except ValueError:
        return Response(status="error", error="file_id와 file_path 입력 형식을 확인해 주세요.").model_dump()
    if not request.file_id.strip():
        return Response(status="missing_input", missing_inputs=["file_id"]).model_dump()
    if not request.file_path:
        return Response(status="missing_input", missing_inputs=["file_path: M1이 file_id에 대응하는 경로 전달"]).model_dump()
    try:
        path = Path(request.file_path)
        _validate_file(path)
    except DocumentInputError as exc:
        return Response(status="error", error=str(exc)).model_dump()
    except Exception as exc:
        logger.warning("파일 검사 실패: %s", type(exc).__name__)
        return Response(status="error", error="파일을 읽을 수 없습니다. 파일 상태와 권한을 확인하세요.").model_dump()
    try:
        return _result(*_read_document(path,backend))
    except Exception as exc:
        logger.warning("문서 처리 실패: %s", type(exc).__name__)
        return Response(status="error", error="문서 처리에 실패했습니다. 설치와 파일 상태를 확인하세요.").model_dump()


def extract_document_facts(file_id: str, file_path: str | None = None) -> dict[str, Any]:
    """공통 기본 Tool은 환경 변수와 관계없이 가벼운 분석만 수행한다."""
    return _extract_with_backend(file_id,file_path,backend="rapidocr")


def main() -> int:
    parser = argparse.ArgumentParser(description="PDF·이미지·DOCX 근로 사실 추출 및 마스킹")
    parser.add_argument("file_path", help="로컬 PDF·JPG·JPEG·PNG·DOCX 파일 경로")
    parser.add_argument("--file-id", default="local_pdf", help="M1이 발급한 파일 ID")
    parser.add_argument("--ocr-backend", choices=["rapidocr","granite"], default="rapidocr", help="직접 실험용 엔진 선택. 기본 Tool은 항상 기본 분석")
    args = parser.parse_args()
    result = _extract_with_backend(args.file_id, args.file_path,backend=args.ocr_backend)
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    return int(result["status"] == "error")


if __name__ == "__main__":
    raise SystemExit(main())
