"""명시된 근로 관련 항목만 로컬 규칙으로 추출한다. 법적 판단은 하지 않는다."""

import argparse
import hashlib
import re
import sys
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path

from extract import PdfPage, extract_pdf_pages
from schemas import AnalysisData, AnalysisResult, Fact, Kind


@dataclass(frozen=True)
class FieldRule:
    field: str
    pattern: str
    unit: str | None
    topic: str
    kinds: tuple[str, ...]
    money: bool = False


# 추가 추출 항목은 이 레지스트리에만 등록한다. 같은 field를 중복 등록하지 않는다.
MONEY = r"(?P<value>(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?)\s*(?P<scale>만)?\s*원"
TIME = r"(?P<value>(?:[01]?\d|2[0-3]):[0-5]\d\s*[~∼〜–—-]\s*(?:[01]?\d|2[0-3]):[0-5]\d)(?!\d)"
LABEL = r"\s*[:：]?\s*"
RULES = (
    FieldRule("monthly_salary", r"(?:월급|월\s*급여)" + LABEL + MONEY, "원/월", "임금", ("contract", "payslip"), True),
    FieldRule("base_salary", r"기본급" + LABEL + MONEY, "원", "임금", ("contract", "payslip"), True),
    FieldRule("hourly_wage", r"시급" + LABEL + MONEY, "원/시간", "임금", ("contract", "work_record"), True),
    FieldRule("work_hours", r"(?:근무시간|근로시간|출퇴근시간)" + LABEL + TIME, None, "근로시간", ("contract", "work_record")),
    FieldRule("break_time", r"휴게시간" + LABEL + TIME, None, "휴게", ("contract", "work_record")),
    FieldRule("break_minutes", r"휴게시간" + LABEL + r"(?P<value>\d+)\s*분", "분", "휴게", ("contract", "work_record")),
    FieldRule("contract_period", r"계약기간" + LABEL + r"(?P<value>\d{4}-\d{2}-\d{2}\s*[~∼-]\s*\d{4}-\d{2}-\d{2})", None, "근로계약", ("contract",)),
    FieldRule("payment_period", r"(?:귀속월|급여기간|지급대상기간)" + LABEL + r"(?P<value>\d{4}[-./년]\s*\d{1,2}월?)", None, "임금", ("payslip",)),
    FieldRule("overtime_pay", r"연장(?:근로)?수당" + LABEL + MONEY, "원", "가산수당", ("payslip",), True),
    FieldRule("night_pay", r"야간(?:근로)?수당" + LABEL + MONEY, "원", "가산수당", ("payslip",), True),
    FieldRule("holiday_pay", r"휴일(?:근로)?수당" + LABEL + MONEY, "원", "가산수당", ("payslip",), True),
    FieldRule("deductions", r"(?:공제합계|총공제액)" + LABEL + MONEY, "원", "임금", ("payslip",), True),
    FieldRule("net_pay", r"(?:실지급액|차인지급액)" + LABEL + MONEY, "원", "임금", ("payslip",), True),
    FieldRule("work_date", r"(?:근무일자|근로일자)" + LABEL + r"(?P<value>\d{4}-\d{2}-\d{2})", None, "근로시간", ("work_record",)),
    FieldRule("overtime_hours", r"연장(?:근로)?시간" + LABEL + r"(?P<value>\d+(?:\.\d+)?)\s*시간", "시간", "가산수당", ("work_record",)),
)
KINDS = {"contract": ("근로계약서", "근로계약"),
         "payslip": ("급여명세서", "임금명세서", "급여 명세서"),
         "work_record": ("근무기록", "근태기록", "출퇴근기록", "실제근로")}


def classify(text: str) -> Kind:
    matches = [kind for kind, labels in KINDS.items() if any(s in text for s in labels)]
    return matches[0] if len(matches) == 1 else "unknown"


def _make_fact(rule: FieldRule, match, page: PdfPage, source_id: str, kind: Kind, user: bool) -> Fact:
    value = match.group("value")
    if rule.money:
        value = format(Decimal(value.replace(",", "")) * (10000 if match.group("scale") else 1), "f")
    token = f"{source_id}:{page.page}:{rule.field}:{match.start()}:{match.end()}"
    return Fact(
        fact_id=hashlib.sha256(token.encode()).hexdigest()[:24], field=rule.field,
        value=value, unit=rule.unit, source="user_statement" if user else "document",
        source_id=source_id, kind=kind, page=None if user else page.page,
        raw_text=match.group(), start=match.start(), end=match.end(),
        extraction_method="user_input" if user else page.extraction_method,
        needs_review=page.extraction_method == "ocr",
    )


def _valid_match(rule: FieldRule, match) -> bool:
    value = match.group("value")
    try:
        if rule.field == "work_date":
            date.fromisoformat(value)
        elif rule.field == "contract_period":
            start, end = re.findall(r"\d{4}-\d{2}-\d{2}", value)
            if date.fromisoformat(start) > date.fromisoformat(end):
                return False
        elif rule.field == "payment_period":
            year, month = re.findall(r"\d+", value)
            date(int(year), int(month), 1)
    except ValueError:
        return False
    return True


def _analyze(pages: list[PdfPage], source_id: str, kind: str, user: bool = False) -> AnalysisResult:
    if kind not in (*KINDS, "auto"):
        return AnalysisResult(status="error", error="지원하지 않는 문서 종류입니다.")
    detected = classify("\n".join(p.raw_text for p in pages)) if kind == "auto" else kind
    if detected == "unknown":
        return AnalysisResult(status="missing_input", missing_inputs=["문서 종류: contract / payslip / work_record"])
    rules = [r for r in RULES if detected in r.kinds]
    facts = []
    for page in pages:
        for rule in rules:
            facts.extend(_make_fact(rule, m, page, source_id, detected, user)
                         for m in re.finditer(rule.pattern, page.raw_text) if _valid_match(rule, m))
    found = {f.field for f in facts}
    unextracted = [r.field for r in rules if r.field not in found]
    data = AnalysisData(
        source_id=source_id, kind=detected, facts=facts,
        review_topics=sorted({r.topic for r in rules if r.field in found}),
        unextracted_fields=unextracted,
        warnings=["미추출 항목은 문서에 없다는 뜻이 아닙니다. 지원 형식 외 표현일 수 있습니다."]
        + (["OCR 사실은 원문 대조가 필요합니다."] if any(f.needs_review for f in facts) else []),
    )
    return AnalysisResult(status="success" if facts else "empty", data=data)


def analyze_document(file_path: str | Path, *, kind: str = "auto") -> AnalysisResult:
    extracted = extract_pdf_pages(file_path)
    if extracted.status == "error":
        return AnalysisResult(status="error", error=extracted.error, missing_inputs=extracted.missing_inputs)
    if extracted.data is None or extracted.status == "empty":
        return AnalysisResult(status="empty", missing_inputs=extracted.missing_inputs)
    try:
        source_id = "doc_" + hashlib.sha256(Path(file_path).read_bytes()).hexdigest()[:24]
    except OSError:
        return AnalysisResult(status="error", error="원본 파일 식별에 실패했습니다.")
    result = _analyze(extracted.data.pages, source_id, kind)
    result.missing_inputs.extend(extracted.missing_inputs)
    return result


def analyze_text(text: str, *, kind: str = "work_record") -> AnalysisResult:
    if not isinstance(text, str) or not text.strip():
        return AnalysisResult(status="missing_input", missing_inputs=["분석할 근로 내용"])
    source_id = "user_" + hashlib.sha256(text.encode()).hexdigest()[:24]
    return _analyze([PdfPage(page=1, raw_text=text)], source_id, kind, user=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="근로 문서·실제근로 기초 분석")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--pdf", help="PDF 파일 경로")
    source.add_argument("--text", help="직접 입력한 근로 내용")
    parser.add_argument("--kind", choices=["auto", *KINDS], default=None)
    args = parser.parse_args()
    result = (analyze_document(args.pdf, kind=args.kind or "auto") if args.pdf
              else analyze_text(args.text, kind=args.kind or "work_record"))
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stdout.write(result.model_dump_json(indent=2) + "\n")
    return int(result.status == "error")


if __name__ == "__main__":
    raise SystemExit(main())
