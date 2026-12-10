"""M3: 로컬 PDF·이미지·DOCX 사실 추출. 법령 판단과 외부 전송은 하지 않는다."""
import argparse
import importlib.util
import json
import logging
import os
import re
import subprocess
import sys
from contextlib import ExitStack, redirect_stdout
from contextvars import ContextVar
from decimal import Decimal
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger(__name__)
MAX_BYTES = 20 * 1024 * 1024
MAX_PAGES = 100
_BASIC_PROGRESS = ContextVar('m3_basic_progress', default=None)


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
    # M1 로컬 검색용 마스킹 본문. API 응답에는 포함하지 않는다.
    masked_pages: list[str] = Field(default_factory=list)
    # masked는 지원 패턴 처리를 뜻한다. 외부 전송 허가가 아니다.
    privacy_review_required: bool = True
    warnings: list[str]
    contract_review: dict[str, Any] = Field(default_factory=dict)
    payslip_review: dict[str, Any] = Field(default_factory=dict)
    source_format: Literal["pdf", "image", "docx", "xlsx", "hwpx", "hwp"] = "pdf"
    location_basis: Literal["pdf_page", "image", "docx_block", "office_block"] = "pdf_page"
    source_locations: list[dict[str, Any]] = Field(default_factory=list)
    reader_backend: str = "pymupdf"
    precision_suggestion: dict[str, Any] = Field(default_factory=dict)
    statement_details: dict[str, Any] = Field(default_factory=dict)
    work_log: dict[str, Any] = Field(default_factory=dict)


class Response(BaseModel):
    """M1 ToolResponse의 5개 키 유지. M3에서 M1을 역방향 import하지 않는다."""
    model_config = ConfigDict(extra="forbid")
    status: Literal["success", "empty", "missing_input", "error"]
    data: DocumentData | dict[str, Any] = Field(default_factory=dict)
    sources: list[dict[str, Any]] = Field(default_factory=list)
    missing_inputs: list[str] = Field(default_factory=list)
    error: str | None = None


# 복합 라벨을 먼저 인식해 '근로자 성명'의 '성명'을 이름으로 소비하지 않는다.
NAME_LABEL = r"(?:(?:근로자|사용자|직원|대표자)(?:[ \t]*\([갑을]\))?\s*(?:성\s*명|이\s*름)|직원명|대표자|성\s*명|이\s*름|근로자)"
NAME = NAME_LABEL + r"(?:\s*\([갑을]\))?(?:\s*[:：]\s*|[ \t]+|\n\s*)([가-힣A-Za-z·]{2,30}(?: [A-Za-z]+){0,3})"
SENSITIVE = (
    (r"(?<![A-Za-z0-9])(?i:EMP)[-_]\d{4,}(?![A-Za-z0-9])", "[사원번호]"),
    (r"(?<!\d)\d{6}\s*[-－]?\s*[1-8]\d{6}(?!\d)", "[주민번호]"),
    (r"(?<!\d)(?:01[016789]|02|0[3-6][1-5])[- .]?\d{3,4}[- .]?\d{4}(?!\d)", "[전화번호]"),
    (r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", "[이메일]"),
    (r"((?:계좌번호|계좌|통장번호)\s*[:：]?\s*(?:[가-힣]+은행\s*)?)(\d[\d -]{7,25}\d)", r"\1[계좌번호]"),
    (r"((?:주소|거주지)\s*[:：]\s*)[^\n]+", r"\1[주소]"),
    (r"((?:사원번호|직원번호|사번)\s*[:：]?\s*)[A-Za-z0-9_-]+", r"\1[사원번호]"),
    (r"(생년월일\s*[:：]?\s*)\d{4}[-./년 ]+\d{1,2}[-./월 ]+\d{1,2}일?", r"\1[생년월일]"),
)
# W/#는 OCR에서 통화기호로 오인식되는 후보다. 라벨·셀 연결 근거 없이 금액으로 쓰지 않는다.
MONEY = (r"(?P<currency>[₩￦WＷ#])?\s*(?P<value>[+−-]?(?:\d{1,3}(?:,\d{3})+|"
         r"\d{1,3}(?:\.\d{3}){2,}|\d+)(?:\.\d+)?)\s*(?P<scale>만)?\s*(?(currency)원?|원)(?![\d.,A-Za-z%])")
TIME = r"(?P<value>(?:[01]?\d|2[0-3]):[0-5]\d\s*[~∼〜–-]\s*(?:[01]?\d|2[0-3]):[0-5]\d)(?!\d)"
# field -> (라벨, 값 패턴, 단위). 추출 항목은 이곳에서만 확장한다.
RULES = {
    "monthly_salary": (r"월급|월\s*급여", MONEY, "원/월"),
    "base_salary": (r"기본급", MONEY, "원"),
    "hourly_wage": (r"시급", MONEY, "원/시간"),
    "bonus": (r"(?<![가-힣A-Za-z])상여금", MONEY, "원"),
    "overtime_pay": (r"연장(?:근로)?수당", MONEY, "원"),
    "night_pay": (r"야간(?:근로)?수당", MONEY, "원"),
    "holiday_pay": (r"휴일(?:근로)?수당", MONEY, "원"),
    "gross_pay": (r"지급\s*총액|총\s*지급액|공제\s*전\s*총액", MONEY, "원"),
    "deductions": (r"공제\s*합계|총\s*공제액|공제\s*총액", MONEY, "원"),
    "net_pay": (r"실\s*지급액|차인\s*지급액|결정\s*\(\s*차인\s*\)\s*지급액", MONEY, "원"),
    "work_hours": (r"소정\s*근로\s*시간|근로\s*시간|근무\s*시간|출퇴근\s*시간", TIME, None),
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
    'bonus': (r'(?:정기|명절|특별)\s*상여금|보너스|상여', '상여금 후보이며 지급 조건·대상 기간·임금 성격 확인 필요'),
    'overtime_pay': (r'잔업\s*(?:수당|대)|연장\s*근무\s*수당', '연장 작업 수당인지 확인'),
    'night_pay': (r'심야\s*(?:수당|대)|야간\s*근무\s*수당', '야간 작업 수당인지 확인'),
    'holiday_pay': (r'특근\s*(?:수당|대)', '특근은 연장·휴일 작업 중 어느 의미인지 확인'),
    'break_time': (r'새참(?:\s*시간)?|쉬는\s*시간|점심\s*시간|중식\s*시간|식사\s*시간', '실제로 자유롭게 쉴 수 있는 휴게시간인지 확인'),
    'break_minutes': (r'새참(?:\s*시간)?|쉬는\s*시간|점심\s*시간|중식\s*시간|식사\s*시간', '기재된 분 단위 후보이며 실제 휴게 여부 확인 필요'),
}
ALIAS_NEGATIVE = re.compile(r'미\s*적용|적용\s*(?:하지\s*않|안\s*함)|종전|과거|변경\s*전|폐기|예시|참고\s*용')
IDENTIFIER_PATTERN = r"(?<!\d)\d{2,6}(?:[-－]\d{2,6}){2,4}(?!\d)"


def _name_candidates(texts):
    names = set()
    labels = [rule[0] for rule in RULES.values()]+[rule[0] for rule in ALIASES.values()]
    for text in texts:
        for match in re.finditer(NAME,text):
            name = match.group(1).strip()
            if re.fullmatch(NAME_LABEL,name):
                continue  # 빈 복합 라벨에서 짧은 라벨로 되돌아간 매칭도 제외한다.
            if any(re.fullmatch(label,name) for label in labels) and re.match(r'[ \t]*[:：\d]',text[match.end():]):
                continue  # 미작성 성명 다음 줄의 '기본급: 금액' 등은 이름이 아니다.
            names.add(name)
    return names


def _mask_pages(texts: list[str]) -> list[str]:
    names = _name_candidates(texts)
    masked = []
    for text in texts:
        for name in sorted(names, key=len, reverse=True):
            text = re.sub(r"(?<![가-힣A-Za-z])" + re.escape(name) + r"(?![가-힣A-Za-z])", "[이름]", text)
        for pattern, replacement in SENSITIVE:
            text = re.sub(pattern, replacement, text)
        # 일반적인 하이픈 계좌번호는 가리되 2026-01-01 같은 날짜는 보존한다.
        text = re.sub(IDENTIFIER_PATTERN,
                      lambda m: "[식별번호]" if len(re.sub(r"\D", "", m.group())) >= 10 else m.group(), text)
        masked.append(text)
    return masked


def _validate_file(path: Path) -> None:
    suffix = path.suffix.lower()
    if suffix not in {".pdf", ".jpg", ".jpeg", ".png", ".docx", ".xlsx", ".hwpx", ".hwp"} or not path.is_file():
        raise DocumentInputError("PDF·이미지·DOCX·XLSX·HWPX·HWP를 사용하세요. XLS는 XLSX로 저장해 주세요.")
    if path.stat().st_size > MAX_BYTES:
        raise DocumentInputError("20MB 이하의 파일만 지원합니다.")
    if suffix == '.hwp' and importlib.util.find_spec('olefile') is None:
        raise DocumentInputError('HWP 읽기에는 requirements-office.txt의 olefile 설치가 필요합니다. HWPX/PDF로 저장해 업로드할 수도 있습니다.')
    if suffix != ".pdf":
        try:
            if suffix == ".docx":
                _format_readers().validate_docx(path)
            elif suffix in {'.xlsx', '.hwpx', '.hwp'}:
                _format_readers().read_text_document(path)
            else:
                _format_readers().validate_image(path)
        except Exception:
            raise DocumentInputError("문서·이미지 형식, 손상 여부 또는 지원 크기를 확인하세요. 암호화·매크로 문서는 지원하지 않습니다.") from None
        return
    with path.open("rb") as stream:
        if b"%PDF-" not in stream.read(1024):
            raise DocumentInputError("유효한 PDF 파일이 아닙니다.")
    import pymupdf
    with pymupdf.open(str(path)) as reader:
        if reader.needs_pass:
            raise DocumentInputError("암호화되지 않은 PDF를 사용해 주세요.")
        if reader.page_count > MAX_PAGES:
            raise DocumentInputError("100쪽 이하의 PDF만 지원합니다.")


class _PDFText(str):
    """공개 읽기 반환형은 유지하며 페이지 내부의 OCR 확인 사유를 전달한다."""


def _pdf_ocr_review(page, text):
    compact = re.sub(r'\s', '', text)
    if not compact or (len(compact) > 80 and text.count('\ufffd') < 3):
        return None
    if hasattr(page, 'get_images'):
        try:
            for image in page.get_images(full=True)[:200]:
                width, height = int(image[2]), int(image[3])
                if min(width, height) >= 400 and width * height >= 250000:
                    return dict(required=True, reason='limited_text_with_large_image',
                                text_character_count=len(compact), automatic_execution=False,
                                original_text_preserved=True)
            return None
        except Exception as exc:
            logger.warning('PDF 이미지 확인 실패: type=%s', type(exc).__name__)
            return dict(required=True, reason='image_resources_unchecked',
                        automatic_execution=False, original_text_preserved=True)
    if not hasattr(page, 'get'):
        return None
    try:
        pending = [(page.get('/Resources', {}), 0)]
        visited = set()
        while pending:
            resources, depth = pending.pop()
            resources = resources.get_object() if hasattr(resources, 'get_object') else resources
            objects = resources.get('/XObject', {})
            objects = objects.get_object() if hasattr(objects, 'get_object') else objects
            for reference in objects.values():
                obj = reference.get_object()
                if id(obj) in visited:
                    continue
                visited.add(id(obj))
                if len(visited) > 200:
                    raise ValueError('PDF image resource limit')
                if obj.get('/Subtype') == '/Image':
                    width, height = int(obj.get('/Width', 0)), int(obj.get('/Height', 0))
                    if min(width, height) >= 400 and width * height >= 250000:
                        return dict(required=True, reason='limited_text_with_large_image',
                                    text_character_count=len(compact), automatic_execution=False,
                                    original_text_preserved=True)
                elif obj.get('/Subtype') == '/Form' and depth < 4:
                    pending.append((obj.get('/Resources', {}), depth + 1))
    except Exception as exc:
        logger.warning('PDF 이미지 확인 실패: type=%s', type(exc).__name__)
        return dict(required=True, reason='image_resources_unchecked',
                    automatic_execution=False, original_text_preserved=True)
    return None


def _read_pages(path: Path) -> tuple[list[str], list[str], list[str]]:
    import pymupdf

    texts, methods, failures = [], [], []
    with pymupdf.open(str(path)) as reader:
        for number in range(1, reader.page_count + 1):
            text, method = '', 'text'
            try:
                # 페이지 접근 자체의 실패도 격리하고 실제 쪽 번호를 유지한다.
                page = reader.load_page(number - 1)
                # sort=True는 일부 한국어 CID 표에서 행 사이에 빈 줄을 삽입해
                # M3의 표/라벨 인식이 끊긴다. PDF 자체의 블록 순서를 유지한다.
                text = (page.get_text('text', sort=False) or '').strip()
            except Exception as exc:
                logger.warning("PDF 페이지 추출 실패: page=%d type=%s", number, type(exc).__name__)
                failures.append(f"{number}쪽 PDF 텍스트 추출 실패: 페이지 상태 또는 원본 확인 필요")
                texts.append(text)
                methods.append(method)
                _pdf_progress(texts, methods, failures, reader.page_count)
                continue
            if text and (review := _pdf_ocr_review(page, text)):
                if review.get('reason') == 'limited_text_with_large_image':
                    try:
                        recognized = _ocr_page(path, number)
                        if isinstance(recognized, str) and recognized.strip():
                            combined = _PDFText(text + '\n' + str(recognized))
                            combined.ocr_tokens = getattr(recognized, 'ocr_tokens', [])
                            combined.image_size = getattr(recognized, 'image_size', None)
                            text, method = combined, 'ocr'
                            review['automatic_execution'] = True
                    except Exception as exc:
                        logger.warning("부분 스캔 OCR 실패: page=%d type=%s", number, type(exc).__name__)
                        failures.append(f"{number}쪽 부분 스캔 OCR 실행 실패: 원본 확인 필요")
                marked = _PDFText(text)
                for attribute in ('ocr_tokens', 'image_size'):
                    if hasattr(text, attribute):
                        setattr(marked, attribute, getattr(text, attribute))
                marked.ocr_review = review
                text = marked
            if not text:
                method = "ocr"
                try:
                    text = _ocr_page(path, number)
                except Exception as exc:
                    logger.warning("OCR 실패: page=%d type=%s", number, type(exc).__name__)
                    failures.append(f"{number}쪽 OCR 실행 실패: 설치·모델 다운로드·페이지 상태 확인 필요")
            texts.append(text)
            methods.append(method)
            _pdf_progress(texts, methods, failures, reader.page_count)
    return texts, methods, failures


def _pdf_parts(texts, methods, failures):
    positions = [_ocr_position(text, page, 'pdf_page') for page, text in enumerate(texts, 1)
                 if hasattr(text, 'ocr_tokens')]
    positions.extend(dict(page=page, kind='pdf_page', ocr_review=text.ocr_review)
                     for page, text in enumerate(texts, 1) if hasattr(text, 'ocr_review'))
    return texts, methods, failures, 'pdf', 'pdf_page', positions, 'pymupdf_rapidocr'


def _pdf_progress(texts, methods, failures, total):
    callback = _BASIC_PROGRESS.get()
    if callback is not None:
        remaining = total - len(texts)
        message = f'기본 분석 미완료: {len(texts)}/{total}쪽 처리. 미완료 쪽은 누락으로 판단하지 마세요.'
        parsed = _pdf_parts(texts + [''] * remaining, methods + ['text'] * remaining, failures + [message])
        callback(_result(*parsed))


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
    if suffix in {'.xlsx', '.hwpx', '.hwp'}:
        texts, methods, failures, locations = _format_readers().read_text_document(path)
        return texts, methods, failures, suffix[1:], 'office_block', locations, 'native_'+suffix[1:]
    if backend == "granite":
        module = _granite_module()
        return module.read_pdf(path) if suffix == ".pdf" else module.read_image(path)
    if suffix == ".pdf":
        texts, methods, failures = _read_pages(path)
        return _pdf_parts(texts, methods, failures)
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

    value = match.group("value").replace('−','-')
    if "scale" in match.re.groupindex:
        if re.fullmatch(r'[+-]?\d{1,3}(?:\.\d{3}){2,}',value):
            value = value.replace('.', '')  # 두 개 이상의 3자리 구분점만 천 단위로 해석.
        value = format(Decimal(value.replace(",", "")) * (10000 if match.group("scale") else 1), "f")
    if field == "payment_period":
        year, month = re.findall(r"\d+", value)
        date(int(year), int(month), 1)
    if field == "contract_period":
        start, end = re.findall(r"\d{4}-\d{2}-\d{2}", value)
        if date.fromisoformat(start) > date.fromisoformat(end):
            raise ValueError("역전된 계약 기간")
    return value


def _money_review_reason(match):
    value = match.group('value')
    if re.fullmatch(r'[+−-]?\d{1,3}\.\d{3}', value):
        return '소수점과 천 단위 구분점이 모호합니다. 원문 대조 전 자동 계산 금지'
    if value.startswith(('-','−')):
        return '음수 조정 금액의 기재를 보존했습니다. 부호·적용 범위 확인 필요'
    if match.groupdict().get('currency') in ('W', 'Ｗ', '#'):
        return 'OCR 통화기호 오인식 후보를 금액으로 연결했습니다. 원문 확인 필요'
    return ''


def _amount_context(text, start, end):
    """대상 기재의 절·행 범위만 확인해 옆 금액의 상태가 전파되지 않게 한다."""
    separators = list(re.finditer(r'[\n|;；]|(?<=원)[,，]',text))
    left = max((m.end() for m in separators if m.end() <= start),default=0)
    right = min((m.start() for m in separators if m.start() >= end),default=len(text))
    context = text[left:right]
    labels = [r for r,p,u in RULES.values() if p==MONEY]
    labels += [r for f,(r,_) in ALIASES.items() if RULES[f][1]==MONEY]
    prefix = r'(?:(?:현재|종전|과거|변경\s*전|미적용|예시|폐기|미지급|미정산|체불)\s*)*'
    pairs = list(re.finditer(prefix+r'(?:'+ '|'.join(labels)+r')\s*[:：|]?\s*'+MONEY,context))
    if len(pairs)>1:
        for i,pair in enumerate(pairs):
            if pair.start() <= start-left and end-left <= pair.end():
                return context[pair.start():pairs[i+1].start() if i+1<len(pairs) else len(context)]
        # 항목 대응을 나눌 수 없는 복합 문장은 제외보다 확인 필요를 우선한다.
        return context+' [문맥 분리 확인 필요]'
    previous = text[:left].rstrip('\n|;； ').rsplit('\n',1)[-1].strip()
    if re.fullmatch(r'(?:(?:종전|과거|변경\s*전|미적용|예시|폐기|미지급|미정산|체불)\s*)+',previous):
        context = previous+' '+context
    return context


def _amount_state(context):
    """금액의 문서상 용도만 구분한다. 지급 의무·체불 여부의 법적 판단이 아니다."""
    compact = re.sub(r'\s+','',context)
    if re.search(r'미지급|미정산|미수령|체불|아직지급되지않|지급하지않',compact):
        return 'needs_review', '미지급·미정산 금액을 보존했습니다. 적용 기간·범위 확인 필요'
    if re.search(r'(?:미적용|예시|폐기)(?:금액)?(?:이|가|은|는)?(?:아님|아니)',compact):
        return 'needs_review', '제외 표현의 부정 문맥 확인 필요'
    if re.search(r'확인필요|미확인|미정|적용여부|적용예정',compact):
        return 'needs_review', '적용 여부가 불명확하여 금액 후보를 보존했습니다'
    if ALIAS_NEGATIVE.search(context):
        return 'excluded', '명시적인 미적용·과거·폐기·예시 금액을 제외했습니다'
    if re.search(r'기존|이전',context):
        return 'needs_review', '기존·이전 금액의 현재 적용 여부 확인 필요'
    return 'keep', ''


def _general_work_hours_label(text, start):
    # 붙임·공백·OCR 줄바꿈으로 분리된 수식어도 확인한다. 다른 시간 항목은 만들지 않는다.
    prefix = re.sub(r'[\s:：|()（）]+','',text[max(0,start-60):start])
    return re.search(r'(?:연장|야간|휴일|초과|잔업|특근)(?:근로|근무)?의?$',prefix) is None


def _collect_facts(texts: list[str], methods: list[str]):
    facts, warnings = [], []
    for number, (text, method) in enumerate(zip(texts, methods), 1):
        for field, (label, pattern, unit) in RULES.items():
            for match in re.finditer(r"(?:" + label + r")\s*[:：]?\s*" + pattern, text):
                if field=='bonus' and re.search(r'(?:정기|명절|특별)\s*$',text[max(0,match.start()-30):match.start()]):
                    continue  # 한정 표현까지 포함한 별칭 경로에서 근거와 확인 필요 표시를 보존한다.
                if pattern==MONEY and '\n' in text[match.start():match.start('value')]:
                    previous = text[:match.start()].rstrip().splitlines()
                    if previous and _money_labels(previous[-1]):
                        warnings.append(f'{number}쪽 {field}: 여러 열의 금액은 텍스트 순서로 연결하지 않습니다. 표 위치 확인 필요.')
                        continue
                if field=='work_hours' and not _general_work_hours_label(text,match.start()):
                    warnings.append(f'{number}쪽: 연장·야간·휴일 등 별도 시간 항목을 일반 work_hours로 추출하지 않았습니다.')
                    continue
                try:
                    value = _value(match, field)
                except ValueError:
                    continue  # 잘못된 날짜는 사실로 채택하지 않는다.
                state, reason = _amount_state(_amount_context(text,match.start(),match.end())) if pattern==MONEY else ('keep','')
                if reason:warnings.append(f'{number}쪽 {field}: {reason}.')
                if state=='excluded':continue
                normalization = _money_review_reason(match) if pattern==MONEY else ''
                if normalization:warnings.append(f'{number}쪽 {field}: {normalization}.')
                facts.append(Fact(field=field, value=value, unit=unit,
                                  raw_text=match.group(), page=number,
                                  extraction_method=method, needs_review=method == "ocr" or state=='needs_review' or bool(normalization)))
    facts, alias_warnings = _merge_alias_facts(facts, texts, methods)
    return facts, list(dict.fromkeys(warnings+alias_warnings))


def _amount_signature(value, unit):
    return Decimal(str(value).replace(',','')), unit


def _mark_amount_conflicts(facts):
    """같은 금액 항목의 모든 원문 후보를 보존하며 선택하지 않는다."""
    grouped = {}
    for fact in facts:
        if (fact.field in RULES and RULES[fact.field][1]==MONEY) or fact.field in CONTRACT_MONEY_FIELDS:
            grouped.setdefault(fact.field,[]).append(fact)
    warnings = []
    for field,group in grouped.items():
        if len({_amount_signature(f.value,f.unit) for f in group})>1:
            for fact in group:fact.needs_review=True
            warnings.append(f'{field}: 같은 항목에 여러 값이 발견됐습니다. 기간·단위·문맥을 확인하세요. 모든 후보를 보존하며 자동 선택하지 않습니다.')
    return warnings


def _merge_alias_facts(facts, texts, methods):
    warnings = []
    keys = {(f.field, f.value, f.unit, f.page) for f in facts}
    for page, (text, method) in enumerate(zip(texts, methods), 1):
        for field, (label, reason) in ALIASES.items():
            _, pattern, unit = RULES[field]
            expression = r'(?<![가-힣A-Za-z])(?P<label>' + label + r')(?![가-힣A-Za-z])\s*[:：|]?\s*' + pattern
            for match in re.finditer(expression, text):
                context = _amount_context(text,match.start(),match.end())
                name = re.sub(r'\s+', '', match.group('label'))
                state, context_reason = _amount_state(context)
                if state=='excluded':
                    warnings.append(f'{page}쪽 {field}: {context_reason}.')
                    continue
                if context_reason:warnings.append(f'{page}쪽 {field}: {context_reason}.')
                value = _value(match, field)
                key = (field, value, unit, page)
                if key not in keys:
                    facts.append(Fact(field=field, value=value, unit=unit, raw_text=match.group(),
                        page=page, extraction_method=method, needs_review=True))
                    keys.add(key)
                note = reason or '동의어를 표준 항목에 연결했습니다. 원문 확인 필요'
                warnings.append(f'{page}쪽 {field}: {name} → {field} 후보. {note}. 자동 계산에 채택하지 마세요.')
    return facts, list(dict.fromkeys(warnings))


def _facts(texts: list[str], methods: list[str]) -> list[Fact]:
    facts = _collect_facts(texts, methods)[0]
    _mark_amount_conflicts(facts)
    return facts


def _token_rect(token):
    points = token.get('_layout_box',token['box'])
    return (min(p[0] for p in points), min(p[1] for p in points),
            max(p[0] for p in points), max(p[1] for p in points))


def _same_row(left, right):
    a, b = _token_rect(left), _token_rect(right)
    overlap = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    return overlap >= .5 * max(1, min(a[3]-a[1], b[3]-b[1]))


def _deskew_layout_locations(locations):
    """행 연결만 회전 보정한다. 공개하는 OCR 원본 좌표와 입력 객체는 보존한다."""
    import math
    from statistics import median
    output=[]
    for location in locations:
        tokens=location.get('ocr_tokens',[]);angles=[]
        for token in tokens:
            points=token['box'];a,b,last=points[0],points[1],points[-1]
            dx,dy=b[0]-a[0],b[1]-a[1];height=math.hypot(last[0]-a[0],last[1]-a[1])
            if dx>max(80,2*height) and abs(dy)<.25*dx and (token.get('confidence') or 0)>=.8:
                angles.append(math.atan2(dy,dx))
        angle=median(angles) if angles else 0
        if len(angles)<8 or not .35<=abs(math.degrees(angle))<=12 or median(abs(a-angle) for a in angles)>math.radians(2.5):
            output.append(location);continue
        cosine,sine=math.cos(angle),math.sin(angle)
        position=dict(location)
        position['ocr_tokens']=[{**t,'_layout_box':[[cosine*x+sine*y,-sine*x+cosine*y] for x,y in t['box']]} for t in tokens]
        output.append(position)
    return output


def _money_labels(text):
    label = text.strip().strip(':：|').strip()
    standard = [field for field,(rule,pattern,_) in RULES.items() if pattern == MONEY and
        (re.fullmatch(rule,label) or (field in ALIASES and re.fullmatch(ALIASES[field][0],label)))]
    return standard


def _privacy_spans(texts):
    """기존 마스킹 규칙의 원문 범위. 문맥에 걸친 토큰도 보수적으로 차단한다."""
    names = _name_candidates(texts)
    patterns = [r'(?<![가-힣A-Za-z])'+re.escape(name)+r'(?![가-힣A-Za-z])' for name in names]
    patterns += [pattern for pattern,_ in SENSITIVE]
    spans = []
    for text in texts:
        ranges = [m.span() for pattern in patterns for m in re.finditer(pattern,text)]
        ranges += [m.span() for m in re.finditer(IDENTIFIER_PATTERN,text)
                   if len(re.sub(r'\D','',m.group())) >= 10]
        spans.append(ranges)
    return spans


def _safe_spatial_locations(texts, locations):
    """원문 OCR 토큰은 복사해서 검사하며 개인정보 후보를 숫자로 복원하지 않는다."""
    if not any(location.get('ocr_tokens') for location in locations):
        return locations, []
    joined = ['\n'.join(t['text'] for t in loc.get('ocr_tokens',[])) for loc in locations]
    token_texts = [t['text'] for loc in locations for t in loc.get('ocr_tokens',[])]
    contexts = list(texts)+joined
    ranges = _privacy_spans(contexts+token_texts)[:len(contexts)]
    masked_tokens = iter(_mask_pages(contexts+token_texts)[len(contexts):])
    safe, warnings = [], []
    for index,location in enumerate(locations):
        tokens, blocked = [], 0
        page_index = location['page']-1
        protected=list(ranges[len(texts)+index])
        # 문자열의 모든 동일 숫자를 차단하지 않고 OCR 토큰의 실제 출현 위치를 검사한다.
        # 원문/토큰 읽기 순서가 다를 때는 일치 구간으로 개인정보 범위를 옮긴다.
        if 0<=page_index<len(texts):
            if contexts[page_index]==joined[index]:protected.extend(ranges[page_index])
            else:
                from difflib import SequenceMatcher
                for block in SequenceMatcher(None,contexts[page_index],joined[index],autojunk=False).get_matching_blocks():
                    for begin,end in ranges[page_index]:
                        left,right=max(begin,block.a),min(end,block.a+block.size)
                        if left<right:protected.append((block.b+left-block.a,block.b+right-block.a))
        cursor=0
        for token in location.get('ocr_tokens',[]):
            raw = token['text']
            sensitive = next(masked_tokens) != raw
            sensitive = sensitive or any(cursor<end and cursor+len(raw)>begin for begin,end in protected)
            cursor+=len(raw)+1
            tokens.append({**token,'text':'' if sensitive else raw})
            blocked += int(sensitive)
        position = dict(location)
        if 'ocr_tokens' in location:position['ocr_tokens']=tokens
        safe.append(position)
        if blocked:
            warnings.append(f'{location["page"]}쪽: 개인정보 마스킹 대상과 겹친 OCR 토큰 {blocked}개를 좌표 연결에서 제외했습니다.')
    return safe, warnings


def _spatial_amount_state(label, candidates, row_text, start, end, page_text):
    row_state = _amount_state(_amount_context(row_text,start,end))
    states = []
    for token,_ in candidates:
        expression = re.escape(label)+r'\s*[:：|]?\s*'+re.escape(token['text'].strip())
        for match in re.finditer(expression,page_text):
            context = _amount_context(page_text,match.start(),match.end())
            following = page_text[match.end():].splitlines()
            if len(following)>1 and not following[0].strip():
                note = following[1].strip()
                if note and note in row_text and re.fullmatch(r'종전|과거|미적용|예시|폐기|미지급|미정산',note):
                    context += ' '+note  # 좌표상 같은 행임을 확인한 독립 상태 토큰만 결합한다.
            states.append(_amount_state(context))
    reviews = [state for state in states if state[0]=='needs_review']
    if reviews:return reviews[0]
    excluded = [state for state in states if state[0]=='excluded']
    if excluded:
        return excluded[0] if len(excluded)==len(states) else ('needs_review','같은 금액 후보의 적용 문맥이 여러 개여서 확인 필요')
    if states and row_state[0]=='excluded':
        return 'needs_review','텍스트 문맥과 좌표상 제외 문맥이 달라 확인 필요'
    return row_state


def _column_money_candidates(label, money, tokens, field):
    """가까운 아래쪽 값만 같은 열로 연결한다. 다른 헤더·중간 행을 건너지 않는다."""
    rect = _token_rect(label)
    peers = [t for t in tokens if _same_row(label,t) and _money_labels(_ocr_label(t))]
    if len(peers)<2 and field not in ('gross_pay','deductions','net_pay'):
        return []
    height = max(1,rect[3]-rect[1])
    candidates = []
    for token,match in money:
        box = _token_rect(token)
        if not 0 <= box[1]-rect[3] <= 3*height:
            continue
        distance = abs(box[0]-rect[0])
        if distance > max(1.5*height,.6*(rect[2]-rect[0])):
            continue
        if any(t['id']!=label['id'] and abs(box[0]-_token_rect(t)[0]) <= distance for t in peers):
            continue
        if any(t['id'] not in (label['id'],token['id']) and
               rect[3] <= _token_rect(t)[1] < box[1] and
               max(rect[0],_token_rect(t)[0]) < min(max(rect[2],box[2]),_token_rect(t)[2])
               for t in tokens):
            continue
        candidates.append((token,match))
    return candidates


def _layout_text_facts(facts, locations):
    """OCR의 여러 줄 금액은 좌표로 재연결해 평탄화로 옆 열을 읽지 않는다."""
    pages = {loc['page'] for loc in locations if loc.get('ocr_tokens')}
    return [f for f in facts if not (f.page in pages and f.extraction_method=='ocr' and
            f.field in RULES and RULES[f.field][1]==MONEY and '\n' in f.raw_text)]


def _money_token_match(text):
    """단위 없는 숫자는 마스킹을 통과한 OCR 셀 후보로만 허용한다."""
    match = re.fullmatch(MONEY,text.strip())
    if match:return match
    if re.fullmatch(r'[+−-]?(?:\d{1,9}|\d{1,3}(?:,\d{3}){1,2})(?:\.\d{1,2})?',text.strip()):
        return re.fullmatch(MONEY,text.strip()+'원')
    return None


def _spatial_facts(facts, locations, texts=None):
    """OCR 좌표는 연결 근거이며, 인식 점수는 값·법적 의미의 정확도 확률이 아니다."""
    output, warnings = [], []
    for location in locations:
        tokens = location.get('ocr_tokens', [])
        page, links = location['page'], []
        # 원문 토큰 텍스트는 응답에 복제하지 않는다. 공개 위치에는 좌표·점수만 보존한다.
        position = {k:v for k,v in location.items() if k != 'ocr_tokens'}
        if 'ocr_tokens' in location:
            position['ocr_tokens'] = [{k:t.get(k) for k in ('id','box','confidence')} for t in tokens]
        money = [(t, _money_token_match(t['text'])) for t in tokens]
        money = [(t,m) for t,m in money if m]
        headers = [t for t in tokens if re.fullmatch(r'(?:약정|지급)?금액|지급액', re.sub(r'\s+','',t['text']))]
        for token in tokens:
            label = token['text'].strip().strip(':：|').strip()
            fields = _money_labels(_ocr_label(token))
            for field in fields:
                rect = _token_rect(token)
                candidates = [(t,m) for t,m in money if _same_row(token,t) and _token_rect(t)[0] >= rect[2]-2]
                direction = 'same_row'
                if not candidates:
                    candidates = _column_money_candidates(token,money,tokens,field)
                    direction = 'same_column_below'
                if not candidates:
                    continue
                row_text = (' '.join(t['text'] for t in sorted(tokens,key=lambda t:_token_rect(t)[0]) if _same_row(token,t))
                            if direction=='same_row' else label+' '+' '.join(t['text'] for t,_ in candidates))
                link = {'field':field, 'label_token_id':token['id'], 'needs_review':True, 'connection_basis':direction,
                    'candidates':[{'value':_value(m,field),'unit':RULES[field][2], 'value_token_id':t['id'],
                        'confidence':t.get('confidence')} for t,m in candidates]}
                label_start = row_text.find(token['text'])
                first_end = row_text.find(candidates[0][0]['text'],label_start)+len(candidates[0][0]['text'])
                page_text = texts[page-1] if texts is not None and 0 < page <= len(texts) else ''
                state, context_reason = _spatial_amount_state(label,candidates,row_text,label_start,first_end,page_text)
                if state=='excluded':
                    values = {_value(m,field) for _,m in candidates}
                    facts[:] = [f for f in facts if not (f.field==field and f.page==page and
                        f.value in values and re.match(re.escape(label)+r'\s*[:：|]?\s*'+MONEY,f.raw_text))]
                    link.update(status='excluded', reasons=[context_reason])
                    links.append(link)
                    warnings.append(f'{page}쪽 {field}: {context_reason}.')
                    continue
                # 같은 행에 금액이 여럿이면 명확한 금액 머리글 열에 속하는 하나만 후보로 좁힌다.
                headed = [(t,m) for t,m in candidates if any(
                    _token_rect(h)[3] < rect[1] and
                    _token_rect(h)[0] <= (_token_rect(t)[0]+_token_rect(t)[2])/2 <= _token_rect(h)[2]
                    for h in headers)]
                selected = candidates if len(candidates)==1 else headed
                reasons = [context_reason] if state=='needs_review' else []
                if len(selected) != 1:
                    reasons.append('같은 행의 여러 금액 중 열을 확정할 수 없음')
                    link.update(status='needs_review',reasons=reasons)
                    links.append(link)
                    warnings.append(f'{page}쪽 {field}: OCR 표에 여러 금액 후보가 있습니다. 자동 선택하지 않았습니다.')
                    continue
                value_token, match = selected[0]
                if any(_money_labels(_ocr_label(t)) and _same_row(token,t) and
                        rect[2] <= _token_rect(t)[0] < _token_rect(value_token)[0] for t in tokens):
                    link.update(status='needs_review',reasons=['항목명과 금액 사이에 다른 항목명이 있음'])
                    links.append(link)
                    warnings.append(f'{page}쪽 {field}: 여러 항목명 사이의 금액 연결을 자동 선택하지 않았습니다.')
                    continue
                scores = [token.get('confidence'), value_token.get('confidence')]
                normalization = _money_review_reason(match)
                if normalization:reasons.append(normalization)
                if not re.fullmatch(MONEY,value_token['text'].strip()):
                    reasons.append('단위 없는 숫자를 금액 라벨의 셀 위치로 연결했습니다. 원문 단위 확인 필요')
                if any(score is None or score < .85 for score in scores):
                    reasons.append('OCR 점수 없음 또는 0.85 미만')
                alias = field in ALIASES and re.fullmatch(ALIASES[field][0],label)
                if alias and ALIASES[field][1]:
                    reasons.append(ALIASES[field][1])
                if len({t['id'] for t in tokens if _same_row(token,t) and _money_labels(_ocr_label(t))}) > 1:
                    reasons.append('같은 행에 다른 항목명도 있어 셀 대응 확인 필요')
                value = _value(match,field)
                existing = [f for f in facts if f.field==field and f.page==page]
                if any(_amount_signature(f.value,f.unit)!=_amount_signature(value,RULES[field][2]) for f in existing):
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


STATEMENT_TYPES = {
    'ind_acc_disability':'장해급여|장해보상', 'ind_acc_survivor':'유족급여|유족보상|장의비',
    'industrial_accident':'산재보험|산재휴업|요양급여', 'maternity_parental':'출산전후|육아휴직',
    'dismissal_notice_pay':'해고예고', 'shutdown_allowance':'휴업수당',
    'overtime_detail':'연장.*야간.*휴일.*계산서|가산수당계산서',
    'annual_leave':'연차미사용|연차수당|미사용연차', 'severance':'퇴직금',
    'travel':'출장여비|여비정산', 'license':'자격수당', 'payroll':'급여명세|임금명세',
}
STATEMENT_LABELS = {
    'gross_pay':r'지급총액|총지급액', 'total_deduction':r'공제총액|총공제액|공제합계',
    'net_pay':r'결정\(차인\)지급액|차인지급액|실지급액',
    'daily_ordinary_wage':'1일통상임금', 'hourly_ordinary_wage':'통상시급',
    'raw_total':'자격수당합계', 'total_expense':'여비총액', 'corp_card_deduction':'법인카드차감액',
    'daily_applied_wage':'적용1일임금', 'applied_daily_allowance':'적용1일휴업수당',
    'gov_support_total':'고용보험지원액', 'company_topup_total':'사업주차액보전액',
    'daily_applied_benefit':'1일산재휴업급여', 'temp_disability_pay':'휴업급여합계',
    'daily_avg_wage':'산재1일평균임금', 'monthly_pension':'월장해보상연금',
    'lump_sum_pay':'장해보상일시금', 'annual_wage_basis':r'급여기초연액\(365일\)',
    'survivor_lump_sum':'유족보상일시금', 'funeral_benefit':r'장의비(?:\(120일분\))?',
}
DATE_LABELS = {'pay_period':r'귀속연월|귀속월|급여기간|지급대상기간',
               'payment_date':r'지급\(결정\)일|임금지급일|급여지급일|지급일',
               'issue_date':r'발행일자|발행일|작성일', 'hire_date':r'입사일|입사일자',
               'retirement_date':r'퇴직일자|퇴직일', 'retire_date':r'퇴사일|퇴직일자|퇴직일',
               'trip_start':'출장시작일', 'trip_end':'출장종료일',
               'shutdown_start':'휴업시작일', 'shutdown_end':'휴업종료일', 'dismissal_date':'해고일자|해고일',
               'leave_start':'휴가시작일', 'leave_end':'휴가종료일', 'accident_date':'재해발생일|사고일자',
               'care_start':'요양시작일', 'care_end':'요양종료일', 'cure_date':r'치유\(판정\)일|치유일',
               'death_date':'사망일자|사망일'}
STATEMENT_CATEGORIES = ('지급','공제','산정기초','여비','자격수당','조정','가산임금','고용보험',
                        '사업주지급','산재급여','요양비','장해연금','장해일시금','월지급액','유족연금','유족일시금','장의비')
DATE_VALUE = r'\d{4}[-./년]\s*\d{1,2}(?:[-./월]\s*\d{1,2}일?)?월?'
ITEM_NAMES = {'기본급':'지급','연장근로수당':'지급','야간근로수당':'지급','휴일근로수당':'지급',
              '식대(비과세)':'지급','식대':'지급','직책수당':'지급','자격수당':'지급','상여금':'지급',
              '중식비(비과세)':'지급','차량유지비(비과세)':'지급','보육수당(비과세)':'지급',
              '국민연금':'공제','건강보험':'공제','장기요양보험':'공제','고용보험':'공제',
              '소득세':'공제','지방소득세':'공제'}
ITEM_ALIASES = {label:'상여금' for label in ('보너스','상여','정기상여금','명절상여금','특별상여금')}
ITEM_ALIASES.update({'본봉':'기본급','국민연금보험료':'국민연금','건강보험료':'건강보험',
                     '장기요양보험료':'장기요양보험','노인장기요양보험료':'장기요양보험',
                     '고용보험료':'고용보험','갑근세':'소득세'})
MEAL_BREAK_LABEL = r'(?:점심|중식|식사)\s*시간'


def _ocr_label(token):
    return token.get('_recognized_label',token['text'])


def _normalize_ocr_labels(locations):
    """숫자를 바꾸지 않는 제한적 라벨 후보 연결. 원문 텍스트는 보존한다."""
    from difflib import SequenceMatcher
    lexicon=[]
    for field,pattern in {**STATEMENT_LABELS,**DATE_LABELS}.items():
        for part in pattern.split('|'):
            if '(?:' not in part:lexicon.append((field,part.replace('\\','')))
    lexicon.extend([('funeral_benefit','장의비'),('funeral_benefit','장의비(120일분)')])
    output=[]
    for location in locations:
        position=dict(location);tokens=[];corrections=[]
        for original in location.get('ocr_tokens',[]):
            token=dict(original);text=re.sub(r'\s+','',token['text']).strip(':：')
            if 5<=len(text)<=32 and not any(text==label for _,label in lexicon):
                scores={}
                for field,label in lexicon:
                    if re.findall(r'\d+',text)!=re.findall(r'\d+',label):continue
                    score=SequenceMatcher(None,text,label,autojunk=False).ratio()
                    if score>scores.get(field,(0,''))[0]:scores[field]=(score,label)
                ranked=sorted(scores.items(),key=lambda pair:pair[1][0],reverse=True)
                if ranked and ranked[0][1][0]>=.86 and (len(ranked)==1 or ranked[0][1][0]-ranked[1][1][0]>=.12):
                    field,(_,label)=ranked[0];token['_recognized_label']=label
                    corrections.append(dict(token_id=token['id'],field=field,normalized_label=label,needs_review=True))
            tokens.append(token)
        if 'ocr_tokens' in location:position['ocr_tokens']=tokens
        if corrections:position['ocr_label_corrections']=corrections
        output.append(position)
    return output


def _cell_values(label, tokens, parser):
    """동일 행 오른쪽 또는 헤더 바로 아래의 유일한 셀만 반환한다."""
    rect=_token_rect(label)
    values=[(t,parser(t['text'])) for t in tokens if t['id']!=label['id']]
    values=[(t,v) for t,v in values if v is not None]
    row=[(t,v) for t,v in values if _same_row(label,t) and _token_rect(t)[0]>=rect[2]-2]
    if row:
        # 같은 행에 있는 다음 라벨은 별도 셀의 시작이다(예: 재해일 / 사망일).
        boundaries=[]
        for token in tokens:
            compact=re.sub(r'\s+','',_ocr_label(token)).strip(':：')
            known=any(re.fullmatch(p,compact) for p in list(STATEMENT_LABELS.values())+list(DATE_LABELS.values()))
            # 날짜 셀 옆의 다른 한글 헤더는 판독 불명이어도 열 경계다. 의미를 추측하지 않는다.
            date_boundary=parser is _date_value and re.fullmatch(r'[가-힣()（）]{2,16}',compact)
            if _same_row(label,token) and _token_rect(token)[0]>=rect[2] and (known or date_boundary):
                boundaries.append(_token_rect(token)[0])
        if boundaries:row=[(t,v) for t,v in row if _token_rect(t)[0]<min(boundaries)]
        # 여러 숫자가 있는 행은 명시적인 금액 머리글 열로만 좁힌다.
        if len(row)>1:
            headers=[t for t in tokens if re.fullmatch(r'(?:지급|산정)?금액(?:\(원\))?',re.sub(r'\s+','',t['text'])) and _token_rect(t)[3]<rect[1]]
            if headers:
                header=max(headers,key=lambda t:_token_rect(t)[1]);left=_token_rect(header)[0]
                right=min((_token_rect(t)[0] for t in tokens if _same_row(header,t) and _token_rect(t)[0]>left),default=float('inf'))
                row=[(t,v) for t,v in row if left<=(_token_rect(t)[0]+_token_rect(t)[2])/2<right]
        if len(row)!=1:return []
        value=row[0][0]
        for token in tokens:
            compact=re.sub(r'\s+','',_ocr_label(token)).strip(':：')
            boundary=any(re.fullmatch(p,compact) for p in list(STATEMENT_LABELS.values())+list(DATE_LABELS.values()))
            if boundary and _same_row(label,token) and rect[2]<=_token_rect(token)[0]<_token_rect(value)[0]:return []
        return row
    below=[]
    for t,v in values:
        box=_token_rect(t);height=max(1,rect[3]-rect[1])
        if not (0<=box[1]-rect[3]<=3*height and abs(box[0]-rect[0])<=max(1.5*height,.6*(rect[2]-rect[0]))):continue
        if any(o['id'] not in (t['id'],label['id']) and rect[3]<=_token_rect(o)[1]<box[1] and
               max(rect[0],_token_rect(o)[0])<min(max(rect[2],box[2]),_token_rect(o)[2]) for o in tokens):continue
        below.append((t,v))
    return below if len(below)==1 else []


def _date_value(value):
    from datetime import date
    if not re.fullmatch(DATE_VALUE,value.strip()):return None
    numbers=list(map(int,re.findall(r'\d+',value)))
    try:
        date(numbers[0],numbers[1],numbers[2] if len(numbers)==3 else 1)
    except (ValueError,IndexError):return None
    return '-'.join([str(numbers[0])]+[f'{n:02d}' for n in numbers[1:]])


def _statement_dates(texts,methods,locations):
    dates={}
    def add(field,value,evidence,page,method):
        if value is None or (field!='pay_period' and len(value)!=10):return
        item=dict(value=value,page=page,raw_text=evidence,extraction_method=method,needs_review=method=='ocr')
        if not any(i['value']==value and i['page']==page for i in dates.setdefault(field,[])):dates[field].append(item)
    for field,label in DATE_LABELS.items():
        spaced=re.sub(r'[가-힣0-9]',lambda m:m.group()+r'\s*',label)
        for page,(text,method) in enumerate(zip(texts,methods),1):
            for m in re.finditer('(?:'+spaced+r')\s*[:：]?\s*('+DATE_VALUE+')',text):
                if method=='ocr' and '\n' in text[m.start():m.start(1)] and any(
                    loc['page']==page and loc.get('ocr_tokens') for loc in locations):continue
                add(field,_date_value(m.group(1)),m.group(),page,method)
        for loc in locations:
            for token in loc.get('ocr_tokens',[]):
                if re.fullmatch(label,re.sub(r'\s+','',_ocr_label(token)).strip(':：')):
                    for value,parsed in _cell_values(token,loc['ocr_tokens'],_date_value):
                        add(field,parsed,token['text']+' | '+value['text'],loc['page'],'ocr')
    return dates


def _statement_category(token,tokens):
    compact=re.sub(r'\s+','',token['text'])
    if compact in STATEMENT_CATEGORIES:return compact
    if compact in ('z급','Z급'):
        rect=_token_rect(token)
        if any(re.sub(r'\s+','',t['text'])=='구분' and _token_rect(t)[3]<rect[1] and
               abs(_token_rect(t)[0]-rect[0])<=1.5*max(1,rect[3]-rect[1]) for t in tokens):return '지급'
    return None


def _mark_repeated_items(items):
    """출현 위치를 보존하고 중복 지급 여부는 결정하지 않는다."""
    groups = {}
    for index, item in enumerate(items, 1):
        name = re.sub(r'\s+', '', item['name'])
        canonical = ITEM_ALIASES.get(name, item.get('canonical_name', name))
        if name in ITEM_ALIASES:
            item.update(canonical_name=canonical, needs_review=True)
            reasons = item.setdefault('review_reasons', [])
            if 'alias_requires_confirmation' not in reasons:
                reasons.append('alias_requires_confirmation')
        try:
            amount = Decimal(str(item['amount']).replace(',', ''))
            normalized = format(amount.normalize(), 'f') if amount.is_finite() else str(item['amount'])
        except (ArithmeticError, ValueError, TypeError):
            normalized = str(item['amount'])
        item.setdefault('occurrence_id', f'item:{index}')
        key = (canonical, normalized, item.get('unit', '원'))
        groups.setdefault(key, []).append(item)
    repeated = []
    for (name, amount, unit), group in groups.items():
        if len(group) < 2:
            continue
        group_id = f'repeat-{len(repeated)+1}'
        repeated.append(dict(group_id=group_id, name=name, amount=amount, unit=unit,
                             occurrence_ids=[i['occurrence_id'] for i in group], count=len(group),
                             resolution='manual_required', automatic_sum_allowed=False))
        for item in group:
            item.update(needs_review=True, possible_repeat=True, repeat_group_id=group_id, automatic_sum_allowed=False)
            reasons = item.setdefault('review_reasons', [])
            if 'repeated_item_requires_confirmation' not in reasons:
                reasons.append('repeated_item_requires_confirmation')
    return repeated


def _native_statement_rows(texts,methods,locations):
    """명시적 열 경계·머리글이 있는 표만 읽는다. 단위·분류를 추측하지 않는다."""
    positions={loc['page']:loc for loc in locations}
    labels={**ITEM_NAMES,**{alias:ITEM_NAMES[target] for alias,target in ITEM_ALIASES.items()}}
    labels.update({'지급총액':'지급','총지급액':'지급','공제합계':'공제','공제총액':'공제',
                   '총공제액':'공제','실지급액':'지급','차인지급액':'지급'})
    output=[]
    header=None
    for page,(text,method) in enumerate(zip(texts,methods),1):
        loc=positions.get(page,{})
        if method=='ocr':
            header=None
            continue
        scope=(loc.get('part'),loc.get('table')) if loc.get('kind')=='table_row' else ('text',page)
        for row,line in enumerate(text.splitlines(),1):
            cells=line.split(' : ') if loc.get('kind')=='table_row' else re.split(r'\s*\|\s*|\t+',line.strip())
            if (len(cells)<2 or loc.get('merged_cells') or
                    loc.get('kind')=='table_row' and len(cells)!=loc.get('column_count')):
                header=None
                continue
            compact=[re.sub(r'\s+','',c) for c in cells]
            # 지급/공제 쌍 또는 구분·항목·금액 열. 중복 머리글은 연결하지 않는다.
            is_header=any(c in ('항목','항목명','지급항목','공제항목') for c in compact) and any('금액' in c or '액(' in c for c in compact)
            horizontal=all(c in labels for c in compact)
            if is_header or horizontal:
                header=(scope,compact,line,horizontal)
                continue
            if header is None or header[0]!=scope or len(header[1])!=len(cells):
                header=None
                continue
            _,headers,heading,horizontal=header
            pairs=[]
            if horizontal:
                pairs=[(labels[name],name,index,index) for index,name in enumerate(headers)]
            else:
                for category in ('지급','공제'):
                    names=[i for i,h in enumerate(headers) if h==category+'항목']
                    amounts=[i for i,h in enumerate(headers) if re.fullmatch(category+r'(?:금액|액)(?:\(원\))?',h)]
                    if len(names)==len(amounts)==1:
                        pairs.append((category,cells[names[0]],names[0],amounts[0]))
                names=[i for i,h in enumerate(headers) if h in ('항목','항목명')]
                amounts=[i for i,h in enumerate(headers) if re.fullmatch(r'금액(?:\(원\))?',h)]
                categories=[i for i,h in enumerate(headers) if h=='구분']
                if not pairs and len(names)==len(amounts)==1 and len(categories)<=1:
                    name=cells[names[0]].strip()
                    category=cells[categories[0]].strip() if categories else labels.get(re.sub(r'\s+','',name))
                    if category in ('지급','공제'):
                        pairs=[(category,name,names[0],amounts[0])]
            for category,name,name_index,amount_index in pairs:
                name=name.strip()
                if not name or re.fullmatch(r'[-_\s]+',name):continue
                amount=cells[amount_index].strip()
                # '(원)' 머리글 또는 셀 자체의 원 단위가 있어야 bare number를 해석한다.
                match=re.fullmatch(MONEY,amount)
                if match is None and headers[amount_index].endswith('(원)'):
                    match=re.fullmatch(MONEY,amount+'원')
                if match is None or _amount_state(line)[0]=='excluded':continue
                total=next((key for key in ('gross_pay','total_deduction','net_pay')
                            if re.fullmatch(STATEMENT_LABELS[key],re.sub(r'\s+','',name))),None)
                output.append(dict(category=category,name=name,amount=_value(match,'base_salary'),
                    raw_text=heading+'\n'+line,page=page,extraction_method=method,
                    occurrence_id=f'native-table:{page}:{row}:{name_index}:{amount_index}',row=row,
                    total_field=total))
    return output


def _statement_items(texts,methods,locations):
    items=[]
    def add(category,name,amount,evidence,page,method,occurrence,row,token_ids=None):
        name=re.sub(r'\s+','',name)
        if any(i['occurrence_id']==occurrence and i['name']==name and i['amount']==amount for i in items):return
        items.append(dict(category=category,name=name,amount=amount,unit='원',page=page,
                          raw_text=evidence,extraction_method=method,needs_review=method=='ocr',
                          occurrence_id=occurrence,row=row,token_ids=token_ids or []))
    table_rows=_native_statement_rows(texts,methods,locations)
    table_lines=set()
    for item in table_rows:
        table_lines.add((item['page'],item['row']))
        if item['total_field']:continue
        add(item['category'],item['name'],item['amount'],item['raw_text'],item['page'],
            item['extraction_method'],item['occurrence_id'],item['row'])
        items[-1]['needs_review']=True
    for loc in locations:
        tokens=loc.get('ocr_tokens',[])
        for label in tokens:
            name=re.sub(r'\s+','',label['text'])
            if not name:continue
            row=sorted([t for t in tokens if _same_row(label,t)],key=lambda t:_token_rect(t)[0])
            category_token=next((t for t in row if _statement_category(t,tokens)),None)
            # 분류 열 자체(예: 고용보험)를 항목명으로 중복 추출하지 않는다.
            if category_token and category_token['id']==label['id'] and any(
                _token_rect(t)[0]>=_token_rect(label)[2] and _money_token_match(t['text']) is None for t in row):continue
            if name not in ITEM_NAMES and name not in ITEM_ALIASES:
                if category_token is None:continue
                following=[t for t in row if _token_rect(t)[0]>=_token_rect(category_token)[2] and
                           _money_token_match(t['text']) is None]
                if not following or following[0]['id']!=label['id']:continue
            category=_statement_category(category_token,tokens) if category_token else ITEM_NAMES[ITEM_ALIASES.get(name,name)]
            matches=_cell_values(label,tokens,_money_token_match)
            if matches:
                value,match=matches[0]
                context=' '.join(t['text'] for t in row)
                if _amount_state(context)[0]!='excluded':
                    add(category,name,_value(match,'base_salary'),context,loc['page'],'ocr',
                        f"ocr:{loc['page']}:{label['id']}:{value['id']}",f"ocr-{label['id']}",[label['id'],value['id']])
    # 네이티브 텍스트/DOCX는 같은 행의 명시적 항목만 읽는다. OCR 좌표 결과와 중복하지 않는다.
    for page,(text,method) in enumerate(zip(texts,methods),1):
        if method=='ocr' and any(l['page']==page and l.get('ocr_tokens') for l in locations):continue
        labels = {**ITEM_NAMES, **{alias:ITEM_NAMES[target] for alias,target in ITEM_ALIASES.items()}}
        for name,category in labels.items():
            spaced=''.join(re.escape(char)+r'[ \t]*' for char in name)
            for m in re.finditer(r'(?<![가-힣])'+spaced+r'[ \t:：|]*'+MONEY,text):
                if (page,text.count('\n',0,m.start())+1) in table_lines:continue
                if name=='상여금' and re.search(r'(?:정기|명절|특별)\s*$',text[max(0,m.start()-30):m.start()]):
                    continue
                if _amount_state(_amount_context(text,m.start(),m.end()))[0]!='excluded':
                    evidence=text[text.rfind('\n',0,m.start())+1:text.find('\n',m.end()) if '\n' in text[m.end():] else len(text)]
                    add(category,name,_value(m,'base_salary'),evidence,page,method,
                        f'text:{page}:{m.start()}:{m.end()}',text.count('\n',0,m.start())+1)
    return items


def _statement_details(texts,methods,locations,facts):
    compact=re.sub(r'\s+','','\n'.join(texts))
    kinds=[kind for kind,pattern in STATEMENT_TYPES.items() if re.search(pattern,compact)]
    # 본문의 연차수당·퇴직금 언급이 문서 표제를 덮어쓰지 않게 한다.
    title=re.sub(r'\s+','',''.join(texts[0].splitlines()[:6])) if texts else ''
    title_kinds=[kind for kind,pattern in STATEMENT_TYPES.items() if re.search(pattern,title)]
    headline=next((line for text in texts for line in text.splitlines() if line.strip()),'')
    heading_kinds=[kind for kind,pattern in STATEMENT_TYPES.items() if re.search(pattern,re.sub(r'\s+','',headline))]
    title_kinds=heading_kinds or title_kinds
    selected=title_kinds or kinds
    kind='contract' if _classify(texts)=='contract' else selected[0] if selected else 'unknown'
    amounts={}
    def add(field,value,page,evidence,method):
        item=dict(value=value,page=page,raw_text=evidence,extraction_method=method,needs_review=method=='ocr')
        if not any(i['value']==value and i['page']==page for i in amounts.setdefault(field,[])):amounts[field].append(item)
    # 표 행 전체를 먼저 보존하여 같은 금액의 짧은 facts 근거가 조건 문구를 가리지 않게 한다.
    for item in _native_statement_rows(texts,methods,locations):
        if item['total_field']:
            add(item['total_field'],item['amount'],item['page'],item['raw_text'],item['extraction_method'])
            amounts[item['total_field']][-1]['needs_review']=True
    for fact in facts:
        key={'deductions':'total_deduction'}.get(fact.field,fact.field)
        if key in STATEMENT_LABELS:add(key,fact.value,fact.page,fact.raw_text,fact.extraction_method)
    for key,label in STATEMENT_LABELS.items():
        if key in ('gross_pay','total_deduction','net_pay'):continue
        for loc in locations:
            for token in loc.get('ocr_tokens',[]):
                if re.fullmatch(label,re.sub(r'\s+','',_ocr_label(token))):
                    for value,match in _cell_values(token,loc['ocr_tokens'],_money_token_match):
                        add(key,_value(match,'base_salary'),loc['page'],token['text']+' | '+value['text'],'ocr')
        for page,(text,method) in enumerate(zip(texts,methods),1):
            spaced=re.sub(r'[가-힣0-9]',lambda m:m.group()+r'[ \t]*',label)
            for m in re.finditer('(?:'+spaced+r')[ \t:：]*'+MONEY,text):
                add(key,_value(m,'base_salary'),page,m.group(),method)
    dates=_statement_dates(texts,methods,locations)
    items=_statement_items(texts,methods,locations) if kind!='contract' else []
    repeat_groups = _mark_repeated_items(items)
    arithmetic={'status':'not_applicable','legal_judgment_performed':False,'checks':[]}
    if kind=='payroll':
        try:arithmetic=_document_checker().check_statement_arithmetic(amounts,items)
        except Exception:arithmetic={'status':'error','legal_judgment_performed':False,'checks':[]}
    return dict(document_type=kind,type_candidates=kinds,critical_amounts=amounts,dates=dates,line_items=items,
                repeat_groups=repeat_groups,arithmetic=arithmetic,privacy_review_required=True,type_selection_requires_confirmation=True)


WORK_DATE = r'(?<!\d)(?:\d{4}[-./년]\s*\d{1,2}[-./월]\s*\d{1,2}일?|\d{1,2}[-./월]\s*\d{1,2}일?)(?!\d)'
WORK_CLOCK = r'(?:익일|다음날)?\s*\d{1,2}:\d{2}'
WORK_RANGE = rf'({WORK_CLOCK})\s*[~∼〜–-]\s*({WORK_CLOCK})'


def _work_role(value):
    compact = re.sub(r'\s+', '', value).strip(':：')
    if re.fullmatch(MEAL_BREAK_LABEL, compact):
        return 'break'
    if re.fullmatch(r'(?:휴게|휴식)(?:시간)?[1-9]?', compact):
        return 'break'
    for role, labels in {'date': ('일자', '날짜', '근무일', '근무일자'),
                         'in': ('출근', '출근시간', '출근시각', '시작'),
                         'out': ('퇴근', '퇴근시간', '퇴근시각', '종료'),
                         'break': ('휴게', '휴게시간', '휴식', '쉬는시간')}.items():
        if compact in labels:
            return role
    return None


def _work_clock(value):
    value = value.strip()
    explicit = bool(re.search(r'익일|다음날', value))
    clean = re.sub(r'익일|다음날', '', value).strip()
    if clean == '24:00':
        return '00:00', True
    if not re.fullmatch(r'(?:[01]?\d|2[0-3]):[0-5]\d', clean):
        return None, explicit
    hour, minute = map(int, clean.split(':'))
    return f'{hour:02d}:{minute:02d}', explicit


def _work_record(date_raw, cells, page, row, method, basis, raw, year, token_ids=None, location=None):
    from datetime import date
    issues = []
    numbers = list(map(int, re.findall(r'\d+', date_raw)))
    if len(numbers) == 2:
        numbers = [year, *numbers] if year else []
        if not year:
            issues.append('date_requires_year')
    try:
        day = date(*numbers).isoformat() if numbers else None
    except (ValueError, TypeError):
        day = None
        issues.append('invalid_date')
    start, start_explicit = _work_clock(cells.get('in', ''))
    end, explicit = _work_clock(cells.get('out', ''))
    for key, clock in [('in', start), ('out', end)]:
        if clock is None:
            raw_clock = cells.get(key, '').strip()
            issues.append(('missing_check_' if raw_clock in ('', '-', '미기재', '누락') else 'invalid_check_') + key)
    offset = 1 if explicit else 0 if start and end and end > start else None
    if start_explicit:
        issues.append('check_in_next_day_confirmation')
        if not explicit:
            offset = None
    if start and end and (explicit or end <= start):
        issues.append('overnight_confirmation' if explicit or end < start else 'equal_clock_times')
    breaks = []
    break_text = cells.get('break', '')
    matches = list(re.finditer(WORK_RANGE, break_text))
    for match in matches:
        left, left_next_day = _work_clock(match.group(1))
        right, next_day = _work_clock(match.group(2))
        if not left or not right:
            issues.append('invalid_break_time')
        crosses = bool(left and right and right <= left)
        if crosses or next_day:
            issues.append('break_overnight_confirmation')
        breaks.append(dict(start=left, end=right, crosses_midnight=crosses,
                           next_day_explicit=left_next_day or next_day,
                           raw_text=match.group()))
    residue = re.sub(WORK_RANGE, '', break_text)
    if re.sub(r'[\s,;/|]', '', residue) not in ('', '없음', '0분'):
        issues.append('unparsed_break_text')
    if not break_text.strip() or break_text.strip() == '-':
        issues.append('breaks_not_recorded')
    if len(breaks) > 1:
        issues.append('multiple_breaks_confirmation')
    issues.extend(cells.get('_issues', []))
    if method == 'ocr':
        issues.append('ocr_verification_required')
    if basis == 'docx_block':
        issues.append('docx_row_verification_required')
    return dict(row_id=f'{basis}:{page}:{row}', date=day, date_raw=date_raw,
                check_in=start, check_in_day_offset=1 if start_explicit else 0,
                check_out=end, check_out_day_offset=offset, breaks=breaks,
                break_text=break_text, page=page, row=row, location_basis=basis,
                source_location=location or {}, token_ids=token_ids or [], raw_text=raw,
                extraction_method=method, needs_review=bool(issues), review_reasons=list(dict.fromkeys(issues)))


def _work_text_cells(line, header):
    parts = re.split(r'\s*\|\s*|\t|\s+:\s+', line)
    if len(parts) > 1 and (not header or len(parts) != len(header)):
        return {'_issues': ['column_count_mismatch' if header else 'unresolved_time_columns']}
    if len(parts) > 1 and header:
        cells = {}
        for i, role in enumerate(header):
            if role == 'meal_break':
                role = 'break'
                cells.setdefault('_issues', []).append('meal_time_requires_confirmation')
            if role and i < len(parts):
                if role == 'break' and role in cells:
                    cells[role] += ', ' + parts[i].strip()
                elif role not in cells:
                    cells[role] = parts[i].strip()
                else:
                    cells.setdefault('_issues', []).append('repeated_time_label')
        return cells
    labels = list(re.finditer(r'퇴근(?:시간|시각)?|출근(?:시간|시각)?|(?:휴게|휴식)(?:시간)?[1-9]?|쉬는시간|' + MEAL_BREAK_LABEL, line))
    if labels:
        cells = {}
        for i, label in enumerate(labels):
            role = _work_role(label.group())
            if re.fullmatch(MEAL_BREAK_LABEL, label.group()):
                cells.setdefault('_issues', []).append('meal_time_requires_confirmation')
            if role:
                value = line[label.end():labels[i+1].start() if i+1 < len(labels) else len(line)].strip(' :：|')
                if role in cells:
                    if role == 'break':
                        cells[role] += ', ' + value
                    else:
                        cells.setdefault('_issues', []).append('repeated_time_label')
                else:
                    cells[role] = value
        leading = list(re.finditer(WORK_RANGE, line[:labels[0].start()]))
        if 'in' not in cells and 'out' not in cells and len(leading) == 1:
            cells.update({'in': leading[0].group(1), 'out': leading[0].group(2)})
        elif len(leading) > 1:
            cells.setdefault('_issues', []).append('multiple_work_intervals')
        return cells
    ranges = list(re.finditer(WORK_RANGE, line))
    outside = re.sub(WORK_RANGE, '', line)
    if len(ranges) == 1 and not re.search(WORK_CLOCK, outside):
        return {'in': ranges[0].group(1), 'out': ranges[0].group(2)}
    return {'_issues': ['unresolved_time_columns']}


def _work_log(texts, methods, locations, basis):
    """읽은 기록만 구조화한다. 연장근로·휴일·수당 적용과 근로시간 합계는 판단하지 않는다."""
    headings = '\n'.join(t for text in texts for t in text.splitlines()[:3])
    applied = bool(re.search(r'근무\s*일지|근태\s*(?:기록|현황)|출퇴근\s*기록|근무\s*기록|출근부', headings))
    first_line = next((line for text in texts for line in text.splitlines() if line.strip()), '')
    if re.search(r'근로\s*계약서|급여\s*명세서|임금\s*명세서', first_line):
        applied = False  # 다른 문서의 '근무일지 참고' 문장을 근태 표제로 사용하지 않는다.
    result = dict(applied=applied, document_type='work_log' if applied else 'unknown', records=[],
                  legal_judgment_performed=False, automatic_calculation=False, warnings=[])
    if not applied:
        return result
    years = set(re.findall(r'(?<!\d)(\d{4})\s*년', '\n'.join(texts)))
    year = int(next(iter(years))) if len(years) == 1 else None
    header, table_key = None, None
    for page, (text, method) in enumerate(zip(texts, methods), 1):
        loc = next((l for l in locations if l['page'] == page), {})
        key = (loc.get('part'), loc.get('table')) if basis == 'docx_block' and loc.get('table') else None
        if key is None or key != table_key:
            header = None
        table_key = key
        tokens = loc.get('ocr_tokens', []) if method == 'ocr' else []
        source = {k: loc[k] for k in ('part', 'table', 'row', 'paragraph', 'physical_page') if k in loc}
        if tokens:
            anchors = [t for t in tokens if re.fullmatch(WORK_DATE, t['text'].strip())]
            for anchor in anchors:
                row_tokens = sorted([t for t in tokens if _same_row(anchor, t)], key=lambda t: _token_rect(t)[0])
                if sum(t in anchors for t in row_tokens) != 1:
                    result['warnings'].append(f'{page}쪽: 같은 행에 날짜가 여러 개 있어 연결하지 않았습니다.')
                    continue
                above = [t for t in tokens if _work_role(t['text']) and _token_rect(t)[3] <= _token_rect(anchor)[1]]
                time_headers = [t for t in above if _work_role(t['text']) in ('in', 'out')]
                cells = {}
                if time_headers:
                    nearest = max(time_headers, key=lambda t: _token_rect(t)[1])
                    heads = sorted([t for t in tokens if _same_row(nearest, t)], key=lambda t: _token_rect(t)[0])
                    for i, head in enumerate(heads):
                        role = _work_role(head['text'])
                        if re.fullmatch(MEAL_BREAK_LABEL, head['text'].strip()):
                            cells.setdefault('_issues', []).append('meal_time_requires_confirmation')
                        if not role or role == 'date':
                            continue
                        left = _token_rect(head)[0] - 2
                        right = _token_rect(heads[i+1])[0] if i+1 < len(heads) else float('inf')
                        value = ' '.join(t['text'] for t in row_tokens if t['id'] != anchor['id'] and
                                         left <= (_token_rect(t)[0]+_token_rect(t)[2])/2 < right)
                        if role == 'break' and role in cells:
                            cells[role] += ', ' + value
                        elif role not in cells:
                            cells[role] = value
                        else:
                            cells.setdefault('_issues', []).append('repeated_time_label')
                else:
                    cells = _work_text_cells(' '.join(t['text'] for t in row_tokens), None)
                result['records'].append(_work_record(anchor['text'], cells, page, f"ocr-{anchor['id']}", method,
                    basis, ' | '.join(t['text'] for t in row_tokens), year, [t['id'] for t in row_tokens], source))
            continue  # 좌표가 있는 OCR을 평탄한 문자열에서 재추출하지 않는다.
        for number, line in enumerate(text.splitlines(), 1):
            parts = re.split(r'\s*\|\s*|\t|\s+:\s+', line)
            roles = [_work_role(p) for p in parts]
            if 'in' in roles and 'out' in roles:
                header = ['meal_break' if re.fullmatch(MEAL_BREAK_LABEL, p.strip()) else role for p,role in zip(parts,roles)]
                continue
            found = re.match(r'\s*('+WORK_DATE+r')(?=\s|[|]|$)', line)
            if not found:
                continue
            cells = _work_text_cells(line[found.end():], None) if len(parts) == 1 else _work_text_cells(line, header)
            result['records'].append(_work_record(found.group(1), cells, page, str(number), method,
                                                   basis, line, year, location=source))
    return result


CONTRACT_TEXT_FIELDS = {
    'workplace': r'근무\s*장소|근무지',
    'job_description': r'업무\s*내용|업무의\s*내용|담당\s*업무',
    'working_days': r'근로\s*일|근무\s*일|근무\s*요일',
    'holidays': r'휴일|주휴일',
    'wage_basis': r'임금\s*기준|임금\s*산정\s*기준',
}
CONTRACT_DATE = r'\d{4}\s*(?:년|[-./])\s*\d{1,2}\s*(?:월|[-./])\s*\d{1,2}\s*(?:일|\.)?'
CONTRACT_MONEY_FIELDS = {'base_hourly_wage', 'weekly_holiday_allowance', 'stated_hourly_total'}


def _contract_value_facts(texts, methods, locations, facts):
    """계약서의 명시된 값·문구·표 셀을 보존한다. 적용 조건과 합계는 판단하지 않는다."""
    if _classify(texts) != 'contract':
        return facts, []
    from datetime import date
    rows = [(page, line, methods[page-1]) for page, text in enumerate(texts, 1)
            for line in text.splitlines() if line.strip()]
    warnings = []
    keys = {(f.field, f.value, f.unit, f.page) for f in facts}

    def add(field, value, raw, page, method, unit=None):
        key = field, value, unit, page
        if field=='contract_period':
            for existing in facts:
                if existing.field==field and existing.page==page and re.sub(r'\s+', '', existing.value)==value:
                    # 기존 value는 유지하고 기간 뒤의 수습·갱신 조건까지 근거에 보존한다.
                    existing.raw_text=raw
                    return
        if key not in keys:
            facts.append(Fact(field=field, value=value, unit=unit, raw_text=raw, page=page,
                              extraction_method=method, needs_review=True))
            keys.add(key)

    boundary = re.compile(r'^\s*(?:[①-⑳]|제\s*\d+\s*조|\d+[.)])')
    labels = '|'.join(CONTRACT_TEXT_FIELDS.values())
    for index, (page, line, method) in enumerate(rows):
        previous = rows[index-1][1] if index else ''
        if re.search(r'근로\s*계약\s*기간|계약\s*기간', line+' '+previous):
            period_source=line
            # 바로 다음 줄이 종료 날짜 자체로 시작할 때만 연결한다. 작성일 등은 합치지 않는다.
            if index+1<len(rows) and re.match(r'^\s*'+CONTRACT_DATE, rows[index+1][1]):
                period_source+='\n'+rows[index+1][1]
            period = re.search('('+CONTRACT_DATE+r')\s*(?:부터|[~∼〜–-])\s*('+CONTRACT_DATE+')', period_source)
            if period:
                try:
                    start, end = [date(*map(int, re.findall(r'\d+', value))).isoformat() for value in period.groups()]
                    if start > end:
                        raise ValueError('계약기간 역전')
                    add('contract_period', start+'~'+end, period_source, page, method)
                except ValueError:
                    warnings.append(f'{page}쪽/블록 계약기간의 날짜 또는 순서 확인 필요')
        for field, label in CONTRACT_TEXT_FIELDS.items():
            match = re.search(r'(?:^\s*(?:[①-⑳]|\d+[.)])?\s*|\s+)(?:'+label+r')\s*[:：]\s*(.+)', line)
            if not match:
                continue
            value = re.split(r'\s+(?=(?:'+labels+r')\s*[:：])', match.group(1), maxsplit=1)[0].strip()
            if not value or not re.sub(r'[_\s()（）.□-]', '', value):
                continue
            continuation = []
            for _, following, _ in rows[index+1:index+4]:
                if boundary.match(following) or re.search(r'(?:'+labels+r')\s*[:：]', following):
                    break
                if field == 'holidays' and following.lstrip().startswith('그 외'):
                    continuation.append(following)
                else:
                    break
            if continuation:
                value += '\n'+'\n'.join(continuation)
            add(field, value, line+('\n'+'\n'.join(continuation) if continuation else ''), page, method)
        # 시/분 표기도 명시된 구간만 정규화하며, 부가 조건은 raw_text에 유지한다.
        for field,label in [('work_hours',r'소정\s*근로시간|근로시간|근무시간'),('break_time',r'휴게\s*시간')]:
            if re.match(r'^\s*(?:[①-⑳]|\d+[.)])?\s*(?:'+label+r')\s*[:：]',line):
                for existing in facts:
                    if existing.field==field and existing.page==page and existing.value in line:
                        if existing.raw_text in line:
                            existing.raw_text=line
                        else:
                            # '소정\n근로시간'처럼 줄바꿈된 기존 라벨은 줄이지 않는다.
                            suffix=line.split(existing.value,1)[1]
                            if suffix and not existing.raw_text.endswith(suffix):
                                existing.raw_text+=suffix
            match=re.match(r'^\s*(?:[①-⑳]|\d+[.)])?\s*(?:'+label+r')\s*[:：]\s*'
                           r'([01]?\d|2[0-3])시\s*(?:([0-5]?\d)분)?\s*(?:부터|[~∼〜–-])\s*'
                           r'([01]?\d|2[0-3])시\s*(?:([0-5]?\d)분)?',line)
            if match:
                sh,sm,eh,em=match.groups()
                add(field,f'{int(sh):02d}:{int(sm or 0):02d}~{int(eh):02d}:{int(em or 0):02d}',line,page,method)
        if re.match(r'^\s*(?:[①-⑳])?\s*시급\b', line) and '주휴수당' in line:
            add('wage_basis', line.strip(), line, page, method)
        if re.match(r'^\s*(?:[①-⑳])?\s*임금은\s*', line):
            add('payment_schedule', line.strip(), line, page, method)
            if re.search(r'근무를?\s*기준|근로를?\s*기준', line):
                add('wage_calculation_basis', line.strip(), line, page, method)
        if re.search(r'제\s*\d+\s*조\s*\(\s*임금\s*관련\s*준수\s*사항', line):
            clauses = []
            for _, following, _ in rows[index+1:]:
                if re.match(r'^\s*제\s*\d+\s*조', following):
                    break
                clauses.append(following)
            if clauses:
                add('wage_conditions', '\n'.join(clauses), line+'\n'+'\n'.join(clauses), page, method)
    # 세로형 표는 셀 2개, 시급 단위가 명확한 라벨만 연결한다.
    for location in locations:
        if location.get('kind')!='table_row' or location.get('column_count')!=2 or location.get('merged_cells'):
            continue
        page=location['page']
        cells=texts[page-1].split(' : ')
        if len(cells)!=2:
            continue
        header=re.sub(r'\s+','',cells[0])
        field={'기본시급':'base_hourly_wage','총시급':'stated_hourly_total'}.get(header)
        # 주휴수당은 월액일 수도 있으므로 같은 표에 시급 기준이 명시된 경우에만 연결한다.
        if header=='주휴수당' and any(l.get('kind')=='table_row' and
                (l.get('part'),l.get('table'))==(location.get('part'),location.get('table')) and
                re.match(r'^\s*기본\s*시급\s*:',texts[l['page']-1]) for l in locations):
            field='weekly_holiday_allowance'
        match=re.fullmatch(MONEY,cells[1].strip())
        if field and match and _amount_state(texts[page-1])[0]!='excluded':
            add(field,_value(match,field),texts[page-1],page,methods[page-1],'원/시간')
    # DOCX의 동일 표에서 인접한 머리글 행과 값 행을 대응시킨다.
    for index in range(1, len(texts)):
        head = next((l for l in locations if l['page']==index), {})
        body = next((l for l in locations if l['page']==index+1), {})
        if not (head.get('kind')==body.get('kind')=='table_row' and
                not head.get('merged_cells') and not body.get('merged_cells') and
                (head.get('part'),head.get('table'))==(body.get('part'),body.get('table')) and
                body.get('row')==head.get('row',0)+1):
            continue
        headers = re.split(r'\s*[:：|]\s*', texts[index-1])
        values = re.split(r'\s*[:：|]\s*', texts[index])
        compact = [re.sub(r'\s+', '', h) for h in headers]
        if '기본시급' not in compact or len(headers)!=len(values):
            continue
        mapping = {'기본시급':'base_hourly_wage','주휴수당':'weekly_holiday_allowance',
                   '계':'stated_hourly_total','합계':'stated_hourly_total','총시급':'stated_hourly_total'}
        for header, value in zip(compact, values):
            field = mapping.get(header)
            match = re.fullmatch(MONEY, value.strip())
            if field and compact.count(header)==1 and match and _amount_state(texts[index-1]+' '+texts[index])[0]!='excluded':
                add(field, _value(match,field), texts[index-1]+'\n'+texts[index], index+1, methods[index], '원/시간')
    return facts, warnings


def _failed_review(message):
    return dict(applied=False, review_type='document_completeness',legal_judgment_performed=False,
        document_status='unreadable',reason=message,reference={},items=[],warnings=[message],
        template_profile='general',template_candidates=[],template_selection_requires_confirmation=True)


def _safe_document_checks(masked, methods, kind, failures, facts, source_format, locations, backend):
    """점검별 실패를 분리해 facts를 보존하며, 오류 원문은 내보내지 않는다."""
    errors=[]
    messages={'contract_review':'계약서 서식 점검 자료·형식을 확인하세요.',
              'payslip_review':'급여명세서 점검 자료·형식을 확인하세요.'}
    reviews={key:_failed_review(message) for key,message in messages.items()}
    try:
        checker=_document_checker()
    except Exception as exc:
        logger.warning('서식 점검 모듈 로딩 실패: type=%s',type(exc).__name__)
        return reviews, {}, ['서식 점검 모듈을 불러오지 못했습니다. 설치·파일 상태를 확인하세요.']
    for key,arguments in [('contract_review',(masked,methods,kind,failures)),
                          ('payslip_review',(masked,methods,kind,failures,checker))]:
        try:
            function=checker.check_contract if key=='contract_review' else checker.check_payslip
            reviews[key]=checker.ContractReview.model_validate(function(*arguments)).model_dump()
        except Exception as exc:
            logger.warning('서식 점검 실패: check=%s type=%s',key,type(exc).__name__)
            errors.append(messages[key])
    suggestion={}
    if backend!='granite_docling':
        try:
            suggestion=checker.suggest_precision(masked,methods,failures,[f.model_dump() for f in facts],source_format,locations)
        except Exception as exc:
            logger.warning('정밀 분석 제안 실패: type=%s',type(exc).__name__)
            errors.append('정밀 분석 제안을 생성하지 못했습니다. 점검 모듈을 확인하세요.')
    return reviews,suggestion,errors


def _result(texts: list[str], methods: list[str], failures: list[str], source_format="pdf", location_basis="pdf_page", source_locations=None, reader_backend="pymupdf") -> dict[str, Any]:
    masked = _mask_pages(texts)
    facts, alias_warnings = _collect_facts(masked, methods)
    facts = _layout_text_facts(facts,source_locations or [])
    safe_locations, privacy_warnings = _safe_spatial_locations(texts,source_locations or [])
    safe_locations = _deskew_layout_locations(safe_locations)
    safe_locations = _normalize_ocr_labels(safe_locations)
    facts, source_locations, spatial_warnings = _spatial_facts(facts,safe_locations,masked)
    contract_errors = []
    try:
        facts, contract_warnings = _contract_value_facts(masked, methods, safe_locations, facts)
    except Exception as exc:
        logger.warning('계약 조건 추출 실패: type=%s', type(exc).__name__)
        contract_warnings = []
        contract_errors.append('계약 조건 구조화 일부 실패: 기존 facts는 보존했으며 원본 확인이 필요합니다.')
    details = _statement_details(masked,methods,safe_locations,facts)
    work_log_errors = []
    try:
        work_log = _work_log(masked, methods, safe_locations, location_basis)
    except Exception as exc:
        logger.warning('근무일지 추출 실패: type=%s', type(exc).__name__)
        work_log = dict(applied=False, document_type='unknown', records=[], warnings=[],
                        legal_judgment_performed=False, automatic_calculation=False)
        work_log_errors.append('근무일지 구조화 일부 실패: 기존 facts는 보존했으며 원본 확인이 필요합니다.')
    conflict_warnings = _mark_amount_conflicts(facts)
    if location_basis in {"docx_block", "office_block"}:
        for fact in facts:
            fact.needs_review = True  # 표의 키-값 대응과 논리 위치를 원본에서 대조한다.
    location_label = "블록" if location_basis in {"docx_block", "office_block"} else "쪽"
    missing = [f"{i}{location_label}의 텍스트 확인 필요" for i, t in enumerate(masked, 1) if not t.strip()]
    if details.get('repeat_groups'):
        missing.append('동일 항목명·금액의 반복 행: 중복 지급인지 단순 재기재인지 원본 확인 필요. 자동 합산하지 않습니다.')
    for location in source_locations or []:
        if location.get('ocr_review', {}).get('required'):
            page = location['page']
            if location['ocr_review'].get('automatic_execution'):
                missing.append(f'{page}쪽 부분 스캔 OCR 결과 원본 확인 필요 (기존 텍스트 보존)')
            else:
                missing.append(f'{page}쪽 부분 텍스트·이미지: OCR 필요 여부 원본 확인 필요 (기존 추출 결과 보존)')
            for fact in facts:
                if fact.page == page:
                    fact.needs_review = True
    kind = _classify(masked)
    if kind == "unknown" and not work_log['applied']:
        missing.append("문서 종류 확인: 근로계약서 / 급여명세서 / 기타")
    for record in work_log['records']:
        if record['needs_review']:
            missing.append(f"{record['page']}{location_label} 근무일지 행 {record['row']}: " + ', '.join(record['review_reasons']))
    warnings = ["규칙 기반 추출이며 미추출 항목을 법적 누락으로 판단하지 않습니다.",
                "라벨 없는 이름·주소와 OCR 오인식은 자동 마스킹이 누락될 수 있습니다. 외부 전송 전 확인하세요."]
    warnings.extend(alias_warnings)
    warnings.extend(privacy_warnings)
    warnings.extend(spatial_warnings)
    warnings.extend(contract_warnings)
    warnings.extend(work_log['warnings'])
    if work_log['applied']:
        warnings.append('근무일지는 기재된 날짜·시각·휴게 구간의 추출 결과입니다. 실제 근로시간·연장근로·수당 적용을 확정하지 않습니다.')
    warnings.extend(w for w in conflict_warnings if w not in warnings)
    if "ocr" in methods:
        warnings.append("OCR 페이지의 금액·시간은 반드시 원본과 대조하세요.")
    if location_basis == "docx_block":
        warnings.append("DOCX의 pages·page는 인쇄 쪽수가 아닌 문단·표 행의 논리 블록 번호입니다. source_locations에서 위치를 확인하세요. 표의 셀 대응·병합은 원본 대조가 필요합니다.")
    if location_basis == 'office_block':
        warnings.append('엑셀·한글의 page는 인쇄 쪽수가 아닌 행·문단 블록 번호입니다. 그림·도형·표 셀 대응은 원본 대조가 필요합니다. 엑셀 수식 셀은 실행·계산에 사용하지 않습니다. HWP는 본문 텍스트만 읽습니다.')
    if reader_backend == "granite_docling":
        warnings.append("Granite의 raw_text·표·위치는 모델 인식 결과이며 실제 원문 전사·정확도를 보증하지 않습니다. 수치와 구조를 원본 대조하세요.")
    reviews,suggestion,check_errors = _safe_document_checks(masked,methods,kind,failures,facts,
        source_format,source_locations or [],reader_backend)
    check_errors.extend(work_log_errors)
    check_errors.extend(contract_errors)
    if details.get('arithmetic',{}).get('status')=='error':check_errors.append('급여 산술 점검 실패: 기존 사실 추출은 보존했습니다.')
    warnings.extend(check_errors)
    structured=details.get('document_type') not in ('contract','unknown') and any(
        details.get(key) for key in ('critical_amounts','dates','line_items'))
    status = "error" if failures or check_errors else "success" if facts or structured or work_log['records'] else "empty"
    error = '사실 추출 결과는 보존했지만 문서 읽기 또는 서식 점검 일부가 실패했습니다. 추가 확인 항목을 확인하세요.' if check_errors else (
        "문서 일부 내용을 읽지 못했습니다. 추가 확인 항목을 확인하세요." if failures else None)
    return Response(status=status, data=DocumentData(kind=kind, pages=len(texts), facts=facts,
                    masked_pages=list(masked),
                    warnings=warnings, contract_review=reviews['contract_review'], payslip_review=reviews['payslip_review'], source_format=source_format,
                    location_basis=location_basis, source_locations=source_locations or [], reader_backend=reader_backend,
                    precision_suggestion=suggestion,statement_details=details,work_log=work_log), missing_inputs=missing + failures + check_errors,
                    error=error).model_dump()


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


@lru_cache(maxsize=1)
def _basic_runtime():
    spec = importlib.util.spec_from_file_location('m3_basic_runtime', Path(__file__).with_name('precision.py'))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _basic_configuration():
    timeout = int(os.environ.get('M3_BASIC_TIMEOUT_SECONDS', '120'))
    slots = int(os.environ.get('M3_BASIC_MAX_CONCURRENT', '2'))
    if not 1 <= timeout <= 1800 or not 1 <= slots <= 8:
        raise ValueError('기본 분석 설정 범위 오류')
    work = Path(os.environ.get('M3_BASIC_WORK_DIR', str(Path(__file__).parent / '.venv' / 'basic-work')))
    return dict(timeout=timeout, slots=slots, work_dir=work)


def _interrupted_basic(last, message):
    result = last or Response(status='error').model_dump()
    result.update(status='error', error=message)
    result['missing_inputs'] = list(dict.fromkeys(result['missing_inputs'] + [message]))
    if result.get('data'):
        result['data']['warnings'].append(message)
    return result


def _read_basic_frames(stdout):
    last = final = None
    for line in stdout.splitlines():
        try:
            frame = json.loads(line)
            result = Response.model_validate(frame['response']).model_dump()
            if result['data']:
                data = DocumentData.model_validate(result['data'])
                if not data.masked or not data.privacy_review_required:
                    raise ValueError('기본 작업 마스킹 표시 오류')
            if frame['type'] == 'progress':
                last = result
            elif frame['type'] == 'result':
                final = result
        except (ValueError, TypeError, KeyError):
            continue  # 미완결 프레임·제3자 출력은 응답이나 로그로 복제하지 않는다.
    return last, final


def _basic_command(request):
    return [sys.executable, '-X', 'utf8', '-B', str(Path(__file__).resolve()),
            str(Path(request.file_path).resolve()), '--file-id=' + request.file_id, '--basic-worker']


def _run_basic_worker(request, config):
    command = _basic_command(request)
    env = os.environ.copy()
    env['PYTHONIOENCODING'] = 'utf-8'
    # A file-launched child has 3_analytics/, not the project root, on sys.path.
    # Office readers use package imports; preserve existing dependency paths too.
    root = str(Path(__file__).resolve().parents[1])
    env['PYTHONPATH'] = os.pathsep.join(filter(None, (root, env.get('PYTHONPATH', ''))))
    runtime = _basic_runtime()
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                          encoding='utf-8', errors='replace', env=env, start_new_session=os.name != 'nt') as process:
        timed_out = False
        try:
            stdout, _ = process.communicate(timeout=config['timeout'])
        except subprocess.TimeoutExpired:
            timed_out = True
            runtime._terminate_tree(process)
            stdout, _ = process.communicate(timeout=10)
        except BaseException:
            runtime._terminate_tree(process)
            process.communicate(timeout=10)
            raise
        last, final = _read_basic_frames(stdout)
        if timed_out:
            return _interrupted_basic(final or last, '기본 분석 시간 초과: 완료된 페이지의 결과를 보존했습니다. 미완료 페이지를 다시 확인하세요.')
        if final is not None:
            return final
        return _interrupted_basic(last, '기본 분석 작업이 중단됐습니다. 완료된 결과가 있으면 보존하고 미완료 내용을 확인하세요.')


def extract_document_facts(file_id: str, file_path: str | None = None) -> dict[str, Any]:
    """기본 분석만 별도 프로세스에서 실행하고 마스킹된 중간 결과를 보존한다."""
    try:
        request = Input(file_id=file_id, file_path=file_path)
    except ValueError:
        return Response(status='error', error='file_id와 file_path 입력 형식을 확인해 주세요.').model_dump()
    if not request.file_id.strip() or not request.file_path:
        return _extract_with_backend(file_id, file_path)
    try:
        config, runtime = _basic_configuration(), _basic_runtime()
        with ExitStack() as stack:
            for slot in range(config['slots']):
                try:
                    stack.enter_context(runtime.exclusive_job(config['work_dir'] / f'slot-{slot}'))
                except runtime.PrecisionBusyError:
                    continue
                return _run_basic_worker(request, config)
            return Response(status='error', error='기본 분석 슬롯이 사용 중입니다. 잠시 후 다시 요청하세요.',
                            missing_inputs=['기본 분석 재시도: 동시 실행 제한']).model_dump()
    except Exception as exc:
        logger.warning('기본 분석 실행 실패: type=%s', type(exc).__name__)
        return Response(status='error', error='기본 분석 설정·작업 폴더 권한·실행 환경을 확인하세요.').model_dump()


def _basic_worker(file_id, file_path):
    output = sys.stdout

    def send(kind, result):
        output.write(json.dumps(dict(type=kind, response=result), ensure_ascii=False) + '\n')
        output.flush()

    token = _BASIC_PROGRESS.set(lambda result: send('progress', result))
    try:
        # 라이브러리 출력은 부모가 폐기하는 stderr로 보내고 마스킹 응답만 stdout에 쓴다.
        with redirect_stdout(sys.stderr):
            result = _extract_with_backend(file_id, file_path)
        send('result', result)
    finally:
        _BASIC_PROGRESS.reset(token)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="PDF·이미지·DOCX 근로 사실 추출 및 마스킹")
    parser.add_argument("file_path", help="로컬 PDF·JPG·JPEG·PNG·DOCX 파일 경로")
    parser.add_argument("--file-id", default="local_pdf", help="M1이 발급한 파일 ID")
    parser.add_argument("--ocr-backend", choices=["rapidocr","granite"], default="rapidocr", help="직접 실험용 엔진 선택. 기본 Tool은 항상 기본 분석")
    parser.add_argument('--basic-worker', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    sys.stdout.reconfigure(encoding="utf-8")
    if args.basic_worker:
        return _basic_worker(args.file_id, args.file_path)
    result = extract_document_facts(args.file_id, args.file_path) if args.ocr_backend == 'rapidocr' else _extract_with_backend(args.file_id, args.file_path, backend='granite')
    sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=2) + "\n")
    return int(result["status"] == "error")


if __name__ == "__main__":
    raise SystemExit(main())
