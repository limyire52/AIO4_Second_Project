"""문서 항목 점검·정밀 제안·분석 비교. 법적 판단·자동 값 선택 없음."""
import hashlib
import json
import re
from collections import defaultdict
from copy import deepcopy
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

# ── 공통 모델·계약서 점검 ──
class Evidence(BaseModel):
    page: int
    raw_text: str
    extraction_method: str


class ItemCheck(BaseModel):
    field: str
    label: str
    status: Literal["present", "missing", "blank", "unreadable", "needs_review"]
    message: str
    needs_review: bool = False
    reference_section: str
    evidence: list[Evidence] = Field(default_factory=list)


class ContractReview(BaseModel):
    applied: bool
    review_type: Literal["document_completeness"] = "document_completeness"
    legal_judgment_performed: Literal[False] = False
    document_status: Literal["checked", "unreadable", "type_unconfirmed", "not_applicable"] = "checked"
    reason: str | None = None
    reference: dict = Field(default_factory=dict)
    items: list[ItemCheck] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    template_profile: str = "general"
    template_candidates: list[dict] = Field(default_factory=list)
    template_selection_requires_confirmation: bool = True


# field: (표시명, 항목 별칭, 고용노동부 2025 개정 일반 서식의 절 번호).
# 법정 필수 목록이 아니며, 기간을 정하지 않은 계약도 근로개시일로 확인한다.
CONTRACT_ITEMS = {
    "contract_period": ("계약기간·근로개시일", r"근로계약기간|계약기간|근로개시일|입사일", "1"),
    "workplace": ("근무장소", r"근무장소|근무지", "2"),
    "job_description": ("업무내용", r"업무의내용|업무내용|담당업무", "3"),
    "work_hours": ("근로시간", r"소정근로시간|근로시간|근무시간", "4"),
    "break_time": ("휴게시간", r"휴게시간|휴게(?=:)|점심시간|중식시간|식사시간", "4"),
    "working_days": ("근로일", r"근로일|근무일|근무요일", "5"),
    "holidays": ("휴일", r"주휴일|휴일(?!근로|수당)|근무일/휴일", "5"),
    "annual_leave": ("연차유급휴가", r"연차유급휴가|연차휴가", "7"),
    "wage_amount": ("임금·보수 금액", r"월급|기본급|시급|일급|(?:월\(일,시간\)|일\(월,시간\)|시간\(일,월\))급|보수(?!는매월|는매주|는매일|는근로자의예금계좌)|임금(?!지급)", "6"),
    "payday": ("임금 지급일", r"임금지급일|급여지급일|지급일|지급기일|(?:임금|보수|급여)는(?=매월|매주|매일)", "6"),
    "payment_method": ("임금 지급방법", r"임금지급방법|급여지급방법|지급방법|(?:보수|임금|급여)는(?=근로자의예금계좌)", "6"),
    "bonus": ("상여금", r"(?:정기|명절|특별)?상여금|보너스|상여(?!금)", "6"),
    "allowances": ("기타급여·제수당", r"기타급여(?:\(제수당등\)|\(제수당\))?|제수당|그밖의수당(?:\(약정수당\))?", "6"),
    "social_insurance": ("사회보험 적용여부", r"사회보험적용여부", "8"),
    "document_delivery": ("계약서 교부·보관 문구", r"근로계약서교부|계약서교부|계약서의보관|계약서보관", "9"),
    "mutual_obligations": ("계약·취업규칙 성실 이행 문구", r"근로계약[,·ㆍ및]?취업규칙등(?:의)?성실한이행의무", "10"),
    "other_terms": ("기타 사항", r"기타(?!급여)|그밖의사항", "11"),
}
ALL_LABELS = re.compile("|".join(f"(?:{v[1]})" for v in CONTRACT_ITEMS.values()))
MESSAGES = {
    "present": "관련 기재를 확인했습니다. 내용의 적법성을 판단한 결과는 아닙니다.",
    "missing": "제공된 판독 가능 텍스트에서 관련 기재를 찾지 못했습니다(누락 의심).",
    "blank": "항목은 있으나 값이 빈칸 또는 미작성 표시입니다.",
    "unreadable": "판독 한계가 있어 기재 유무를 확정할 수 없습니다.",
    "needs_review": "참조 규정·부분 기재·미선택 서식 등으로 추가 확인이 필요합니다.",
}


def _source() -> dict:
    folder = Path(__file__).with_name("reference")
    meta = json.loads((folder / "contract_forms_catalog.json").read_text(encoding="utf-8"))
    for asset in meta["files"]:
        if hashlib.sha256((folder / asset["path"]).read_bytes()).hexdigest() != asset["sha256"]:
            raise ValueError("기준 서식 파일의 해시가 출처 기록과 다릅니다.")
    return meta


def _templates(texts):
    folder = Path(__file__).with_name("reference")
    catalog = json.loads((folder / "contract_forms_catalog.json").read_text(encoding="utf-8"))
    for asset in catalog["files"]:
        if hashlib.sha256((folder / asset["path"]).read_bytes()).hexdigest() != asset["sha256"]:
            raise ValueError("다양한 서식의 원문 해시가 일치하지 않습니다.")
    text = _compact("\n".join(texts))
    patterns = {"indefinite": r"기간의정함이없는경우", "fixed_term": r"기간의정함이있는경우",
                "minor": r"연소근로자|연소자.{0,15}근로계약서", "construction_daily": r"건설일용근로자",
                "part_time": r"단시간근로자", "guardian_consent": r"친권자\(후견인\)동의서"}
    candidates = [dict(id=f["id"], title=f["title"], reason="문서의 유형 표현과 일치", reference_id=catalog["reference_id"])
                  for f in catalog["forms"] if re.search(patterns[f["id"]], text)]
    contracts = [c for c in candidates if c["id"] != "guardian_consent"]
    profile = contracts[0]["id"] if len(contracts) == 1 else "general"
    items = dict(CONTRACT_ITEMS)
    if profile == "minor":
        items.update(family_certificate=("가족관계 증명서 제출 기재", r"가족관계기록사항에관한증명서제출여부|가족관계증명서제출여부", "8"),
                     guardian_consent=("친권자·후견인 동의서 구비 기재", r"친권자또는후견인의동의서구비여부|동의서구비여부", "8"))
        for key, section in {"social_insurance":"9", "document_delivery":"10", "mutual_obligations":"11", "other_terms":"12"}.items():
            items[key] = (*items[key][:2], section)
    if profile == "part_time":
        items.update(daily_schedule=("근로일 및 근로일별 근로시간", r"근로일및근로일별근로시간", "4"),
                     extra_work_rate=("초과근로 가산임금률", r"초과근로에대한가산임금률", "5"))
        for key in ("wage_amount", "bonus", "allowances", "payday", "payment_method"):
            items[key] = (*items[key][:2], "5")
        for key, section in {"working_days":"4", "holidays":"4", "annual_leave":"6", "social_insurance":"7",
                             "document_delivery":"8", "mutual_obligations":"9", "other_terms":"10"}.items():
            items[key] = (*items[key][:2], section)
    return profile, candidates, items, catalog


def _compact(text: str) -> str:
    return re.sub(r"\s+", "", text).replace("：", ":")


def _state(value: str, field: str) -> str:
    compact = _compact(value).lstrip(":은는-○ㆍ·")
    if "\ufffd" in compact or "[판독불가]" in compact:
        return "unreadable"
    compact = re.sub(r"(?:로한다|으로한다|로하며|으로하며|로정한다)[.,。]?$", "", compact)
    if not compact or not re.sub(r"[_…\.\-()（）\[\]□○\s:년월일시분원부터까지급]", "", compact):
        return "blank"
    if re.search(r"별첨|별도|취업규칙|내규|규정|법령|근로기준법|추후|미정|협의|준용|「|『", compact):
        return "needs_review"
    if re.search(r"_{2,}|□|[（(][)）]", compact) or "[판독불가]" in compact:
        return "needs_review"
    if field == "daily_schedule":
        return "needs_review"  # 평탄화된 표에서 요일·시간 셀의 대응을 확정하지 않는다.
    if field == "extra_work_rate" and not re.search(r"\d+(?:\.\d+)?%", compact):
        return "blank" if compact == "%" else "needs_review"
    if field == "wage_amount" and not re.search(r"\d[\d,]*(?:\.\d+)?만?원", compact):
        return "blank" if re.match(r"(?:월|일|시간)?원", compact) else "needs_review"
    if field == "payday" and not re.search(r"\d{1,2}일|말일|매일|익일", compact):
        return "needs_review"
    if field == "document_delivery":
        return "needs_review"  # 문구가 있어도 실제 교부 여부는 사용자에게 확인한다.
    if field == "holidays" and not re.search(r"요일|토요일|일요일|공휴일|유급|무급", compact):
        return "needs_review"
    return "present"


def _candidates(field: str, lines: list[tuple[int, str, str]], items=None, state_fn=None) -> list[tuple[str, Evidence]]:
    items = CONTRACT_ITEMS if items is None else items
    state_fn = _state if state_fn is None else state_fn
    all_labels = re.compile("|".join(f"(?:{v[1]})" for v in items.values()))
    prefix = r"(?:^|[(（])" if field == "break_time" else r"^(?:\d+[.)]|[○•·ㆍㅇ-])*"
    pattern = re.compile(prefix + "(?:" + items[field][1] + ")")
    found = []
    for index, (page, raw, method) in enumerate(lines):
        compact = _compact(raw)
        match = pattern.search(compact)
        if match is None:
            continue
        tail = compact[match.end():]
        if field == "social_insurance":
            tail = re.sub(r"^[:：]?\(해당란에체크\)", "", tail)
        tail = re.sub(r"^\([^)]{1,10}\)(?=:)", "", tail)
        # 「근무장소 및 업무내용」 같은 묶음 제목은 개별 항목 값이 아니다.
        if tail.startswith(("및", "/")) and ":" not in tail:
            continue
        excerpt, value = raw, tail
        if (not tail or tail == ":") and index + 1 < len(lines):
            next_page, next_line, _ = lines[index + 1]
            next_compact = _compact(next_line)
            if next_page == page and not all_labels.search(next_compact) and not re.match(r"\d+[.)]", next_compact):
                value = next_compact
                excerpt += "\n" + next_line
        state = state_fn(value, field)
        if not tail and not value and re.match(r"^\d+[.)]", compact):
            continue
        if not tail and state == "blank":
            state = "needs_review"  # 제목만으로 실제 빈 입력칸을 확정하지 않는다.
        found.append((state, Evidence(page=page, raw_text=excerpt, extraction_method=method)))
    return found


def check_contract(texts: list[str], methods: list[str], kind: str, failures: list[str]) -> dict:
    reference = _source()
    if kind != "contract":
        unreadable = not any(t.strip() for t in texts) or bool(failures)
        state = "not_applicable" if kind == "payslip" else "unreadable" if unreadable else "type_unconfirmed"
        return ContractReview(applied=False, document_status=state,
                              reason="판독 불가로 문서 종류를 확인할 수 없습니다." if unreadable else "근로계약서로 분류되지 않아 점검하지 않았습니다.",
                              reference=reference).model_dump()
    profile, candidates, items, catalog = _templates(texts)
    if profile != "general":
        reference = {k: catalog[k] for k in ("reference_id", "url", "retrieved_on", "scope", "effective_date", "files")}
        reference["template_id"] = profile
    lines = [(n, line, method) for n, (text, method) in enumerate(zip(texts, methods), 1)
             for line in text.splitlines() if line.strip()]
    uncertain = bool(failures) or any(not t.strip() or "\ufffd" in t or m == "ocr"
                                     for t, m in zip(texts, methods))
    checks = []
    for field, (label, _, section) in items.items():
        found = _candidates(field, lines, items=items)
        states = [state for state, _ in found]
        state = next((s for s in ("present", "needs_review", "blank", "unreadable") if s in states),
                     "unreadable" if uncertain else "missing")
        if "present" in states and "blank" in states:
            state = "needs_review"
        evidence = [e for _, e in found]
        if state in ('present', 'needs_review') and (
            field=='bonus' and any(re.search(r'보너스|(?:정기|명절|특별)\s*상여금|상여(?!금)',e.raw_text) for e in evidence)
            or field=='break_time' and any(re.search(r'점심|중식|식사',e.raw_text) for e in evidence)):
            state='needs_review'
        checks.append(ItemCheck(field=field, label=label, status=state, message=MESSAGES[state],
                                needs_review=state != "present" or any(e.extraction_method == "ocr" for e in evidence),
                                reference_section=section, evidence=evidence))
    return ContractReview(applied=True, reference=reference, items=checks, template_profile=profile,
                          template_candidates=candidates, warnings=[
        reference["scope"], "기재 확인은 법적 적정성·법정 필수 여부 판단이 아닙니다.",
        "missing은 제공된 텍스트에서 미확인이라는 뜻이며 실제 누락 확정이 아닙니다.",
        "OCR·빈 페이지가 있으면 발견하지 못한 항목은 unreadable로 보수적으로 표시합니다.",
        "서식 후보는 표현 기반이며 사용자의 실제 고용유형 확인이 필요합니다. 다중·불명 유형은 일반 항목만 점검합니다.",
    ]).model_dump()

# ── 급여명세서 점검 ──
# 공통 Evidence/ItemCheck와 상태 형식은 이 파일의 공통 점검 영역에서 재사용한다.
# field -> (표시명, 문서 별칭, 공식 안내 항목 번호)
PAYSLIP_ITEMS = {
    "employee_identity": ("근로자 식별정보", r"근로자성명|직원명|성명|이름|사원번호|직원번호|생년월일", "1"),
    "payment_date": ("임금 지급일", r"임금지급일|급여지급일|지급일", "2"),
    "gross_pay": ("임금 총액(공제 전)", r"지급합계|총지급액|지급총액|임금총액|급여총액", "3"),
    "wage_components": ("임금 항목별 금액", r"기본급|연장(?:근로)?수당|야간(?:근로)?수당|휴일(?:근로)?수당|식대|상여금|성과급|보너스|상여(?!금)", "4"),
    "calculation_method": ("임금 계산방법", r"(?:연장(?:근로)?수당|야간(?:근로)?수당|휴일(?:근로)?수당)?계산방법|산출식|산출방법|계산식", "5"),
    "deduction_items": ("공제 항목별 금액", r"소득세|지방소득세|국민연금|건강보험|장기요양보험|고용보험|공제항목", "6"),
    "deduction_total": ("공제 총액", r"공제합계|총공제액|공제총액", "6"),
}
PAYSLIP_CONDITIONAL = {"calculation_method", "deduction_items", "deduction_total"}
PAYSLIP_BOUNDARIES = {
    **PAYSLIP_ITEMS,
    "_period": ("기간", r"귀속월|급여기간|지급대상기간", ""),
    "_net": ("실지급액", r"실지급액|차인지급액", ""),
    "_private": ("개인정보", r"주민번호|전화번호|이메일|계좌번호|주소", ""),
}


def _payslip_state(value, field, common):
    compact = common._compact(value).lstrip(":-○ㆍ·")
    state = common._state(value, field)
    if state != "present":
        return state
    if field == "payment_date":
        try:
            match = re.search(r"(\d{4})[-./년](\d{1,2})[-./월](\d{1,2})일?", compact)
            if match:
                date(*map(int, match.groups()))
                return "present"
        except ValueError:
            return "needs_review"
        return "present" if re.fullmatch(r"매월(?:[1-9]|[12]\d|3[01])일|매월말일", compact) else "needs_review"
    if field in {"gross_pay", "wage_components", "deduction_items", "deduction_total"}:
        if re.search(r"(?:없음|공제없음)", compact):
            return "present" if field.startswith("deduction") else "needs_review"
        return "present" if re.search(r"\d[\d,]*(?:\.\d+)?원", compact) else "needs_review"
    if field == "calculation_method":
        return "present" if re.search(r"[×xX*=]|곱|시간당|일당", compact) else "needs_review"
    return "present"


def _payslip_source():
    return json.loads(Path(__file__).with_name("reference").joinpath("payslip_sources.json").read_text(encoding="utf-8"))


def check_payslip(texts, methods, kind, failures, common):
    reference = _payslip_source()
    if kind != "payslip":
        return common.ContractReview(applied=False, document_status="not_applicable" if kind == "contract" else "type_unconfirmed",
                                     reason="급여명세서로 분류되지 않아 점검하지 않았습니다.", reference=reference).model_dump()
    lines = [(n, line, method) for n, (text, method) in enumerate(zip(texts, methods), 1)
             for line in text.splitlines() if line.strip()]
    uncertain = bool(failures) or any(not t.strip() or "\ufffd" in t or m == "ocr" for t, m in zip(texts, methods))
    checks = []
    for field, (label, _, section) in PAYSLIP_ITEMS.items():
        candidates = common._candidates(field, lines, PAYSLIP_BOUNDARIES, lambda value, key: _payslip_state(value, key, common))
        states = [state for state, _ in candidates]
        fallback = "unreadable" if uncertain else "needs_review" if field in PAYSLIP_CONDITIONAL else "missing"
        state = next((s for s in ("present", "needs_review", "blank", "unreadable") if s in states), fallback)
        if "present" in states and "blank" in states:
            state = "needs_review"
        evidence = [e for _, e in candidates]
        message = common.MESSAGES[state]
        if not candidates and field in PAYSLIP_CONDITIONAL and not uncertain:
            message = "관련 기재를 찾지 못했습니다. 적용·필요 여부는 법령 담당 모듈에서 별도 확인해야 합니다."
        checks.append(common.ItemCheck(field=field, label=label, status=state, message=message,
                      needs_review=state != "present" or any(e.extraction_method == "ocr" for e in evidence),
                      reference_section=section, evidence=evidence))
    return common.ContractReview(applied=True, reference=reference, items=checks, warnings=[
        "법적 판단·필수 여부·계산 정확도는 검사하지 않습니다. 위법 의심 판단은 법령 모듈에 맡깁니다.",
        "항목별 금액은 발견한 기재만 확인하며 전체 수당·공제 목록의 완전성을 보증하지 않습니다.",
        "계산방법·공제내역의 적용 조건은 이 모듈에서 판단하지 않습니다.",
        "마스킹된 식별정보는 기재 유무만 확인하며 실제 값·동일인 여부는 판단하지 않습니다.",
    ]).model_dump()

def check_statement_arithmetic(amounts,items):
    """문서 기재 수치의 산술 관계만 점검한다. 지급 의무·법적 적정성은 판단하지 않는다."""
    def unique(key):
        try:
            values={Decimal(str(i['value']).replace(',', '')) for i in amounts.get(key,[])}
            return values.pop() if len(values)==1 else None
        except (InvalidOperation,KeyError,TypeError):return None
    gross,deduction,net=(unique(k) for k in ('gross_pay','total_deduction','net_pay'))
    checks=[]
    if all(v is not None for v in (gross,deduction,net)):
        checks.append(dict(check='gross_minus_deductions',status='matches' if gross-deduction==net else 'mismatch',
                           expected=str(gross-deduction),actual=str(net),needs_review=True))
    else:checks.append(dict(check='gross_minus_deductions',status='incomplete',needs_review=True))
    grouped = defaultdict(list)
    for item in items:
        if item.get('name'):
            grouped[(re.sub(r'\s+', '', item.get('canonical_name',item['name'])), Decimal(str(item['amount']).replace(',', '')), item.get('unit', '원'))].append(item)
    blocked = {i['category'] for group in grouped.values() if len(group)>1 for i in group}
    blocked.update(i['category'] for i in items if i.get('automatic_sum_allowed') is False)
    for category,total in (('지급',gross),('공제',deduction)):
        found=[i for i in items if i['category']==category]
        if category in blocked:
            checks.append(dict(check='item_sum_'+category,status='incomplete',observed_sum=None,
                               declared_total=str(total) if total is not None else None,needs_review=True,
                               reason='repeated_item_requires_confirmation',automatic_sum_allowed=False))
            continue
        summed=sum((Decimal(str(i['amount']).replace(',', '')) for i in found),Decimal(0))
        # 인식한 항목의 완전성을 보증하지 않으므로 합계 미달은 산술 오류로 확정하지 않는다.
        checks.append(dict(check='item_sum_'+category,status='matches' if found and total==summed else 'incomplete',
                           observed_sum=str(summed),declared_total=str(total) if total is not None else None,needs_review=True))
    mismatch=any(c['status']=='mismatch' for c in checks)
    return dict(status='mismatch' if mismatch else 'consistent' if all(c['status']=='matches' for c in checks) else 'incomplete',
                detected_error=True if mismatch else False if all(c['status']=='matches' for c in checks) else None,
                checks=checks,legal_judgment_performed=False,repeat_review_required=bool(blocked))


# ── 정밀 분석 제안·결과 비교 ──
def suggest_precision(texts, methods, failures, facts, source_format, locations):
    reasons = []
    def add(code, message, pages):
        reasons.append(dict(code=code, message=message, locations=sorted(set(pages))))
    for page, (text, method) in enumerate(zip(texts,methods),1):
        if not text.strip():
            add('unreadable_content','기본 분석에서 내용을 읽지 못한 위치입니다.',[page])
        elif text.count('\ufffd') >= 3 or (method=='ocr' and len(re.sub(r'\s','',text))<20):
            add('limited_recognition','인식 글자가 적거나 손상된 글자가 있어 원본 대조가 필요합니다.',[page])
        if any(len(re.findall(r'\d[\d,]*\s*원',line))>=3 for line in text.splitlines()):
            add('multiple_amounts_in_row','한 줄에 금액이 여러 개 있어 항목과 금액의 대응 확인이 필요합니다.',[page])
    groups=defaultdict(list)
    for f in facts:
        groups[(f['field'],f.get('unit'))].append(f)
    for (field,_), group in groups.items():
        if len({str(f['value']).replace(' ','') for f in group})>1:
            add('different_values_for_field',f'{field}: 서로 다른 값이 발견됐습니다. 대상·기간 차이인지 확인하세요.',[f['page'] for f in group])
    for loc in locations:
        if loc.get('ocr_review', {}).get('required'):
            add('partial_text_ocr_review','부분 텍스트와 이미지가 있거나 이미지 검사가 미완료입니다. 기존 결과를 보존하고 OCR 필요 여부를 확인하세요.',[loc['page']])
        if loc.get('kind')=='table_row' and (loc.get('column_count',0)>2 or loc.get('merged_cells')):
            add('complex_table','다열·병합 표의 항목 대응을 확인해야 합니다.',[loc['page']])
    if failures:
        add('incomplete_reader','기본 분석에서 읽지 못한 콘텐츠가 있습니다.',[])
    targets=sorted({p for reason in reasons for p in reason['locations']})
    native = source_format in {'docx', 'xlsx', 'hwpx', 'hwp'}
    conversion=bool(reasons) and native
    return dict(recommended=bool(reasons),reasons=reasons,
                target_pages=[] if native else targets,
                target_blocks=targets if native else [],
                requires_conversion=conversion,
                next_action='convert_to_pdf_or_image' if conversion else 'request_precision' if reasons else 'use_basic_result',
                automatic_execution=False,
                note='항목 미기재만으로 정밀 분석을 권하지 않습니다. 제안은 판독·구조 확인용이며 위법 판단이 아닙니다.')


def _signature(fact):
    value=str(fact['value']).strip()
    if fact.get('unit') in {'원','원/월','원/시간','분'}:
        try:
            number=Decimal(value.replace(',',''))
            if number.is_finite():value=str(number.normalize())
        except InvalidOperation:
            pass
    else:
        value=re.sub(r'\s+','',value)
    return value,fact.get('unit')


def compare_results(basic, precise, analyzed_pages):
    """선택 페이지의 사실만 비교한다. 미발견은 부재·누락 확정이 아니다."""
    sides=[]
    for result in (basic,precise):
        grouped=defaultdict(list)
        for f in result.get('data',{}).get('facts',[]):
            if f['page'] in analyzed_pages:
                grouped[(f['field'],f['page'])].append(deepcopy(f))
        sides.append(grouped)
    rows=[]
    for field,page in sorted(set(sides[0])|set(sides[1])):
        before,after=sides[0].get((field,page),[]),sides[1].get((field,page),[])
        a,b={_signature(f) for f in before},{_signature(f) for f in after}
        if not a:status='only_precision'
        elif not b:status='only_basic'
        elif len(a)>1 or len(b)>1:status='multiple_values'
        elif a==b:status='same'
        else:status='different'
        messages={'same':'두 결과가 같아도 원본 정확도·법적 적정성을 확정하지 않습니다.',
                  'different':'값 또는 단위가 다릅니다. 원본과 두 근거를 대조하세요.',
                  'multiple_values':'같은 위치·항목에 값이 여러 개입니다. 적용 대상과 셀 대응을 확인하세요.',
                  'only_precision':'정밀 분석에서만 발견했습니다. 새 값 채택 전 원본을 확인하세요.',
                  'only_basic':'기본 분석에서만 발견했습니다. 정밀 분석의 미발견을 부재로 판단하지 마세요.'}
        rows.append(dict(field=field,page=page,status=status,basic_facts=before,precision_facts=after,
                         needs_review=status!='same' or any(f.get('needs_review') for f in before+after),
                         selected_value=None,message=messages[status]))
    issues=[]
    if precise['status']!='success':issues.append('정밀 분석이 정상 완료되지 않았습니다. 기본 결과를 유지하세요.')
    if basic.get('data',{}).get('kind')!=precise.get('data',{}).get('kind'):
        issues.append('문서 종류 분류가 다릅니다. 원본 문서 유형을 확인하세요.')
    return dict(automatic_overwrite=False,baseline_preserved=True,authoritative_result='basic_result',
                scope_pages=analyzed_pages,rows=rows,issues=issues,
                counts={status:sum(row['status']==status for row in rows) for status in ('same','different','multiple_values','only_basic','only_precision')},
                requires_confirmation=any(r['needs_review'] for r in rows) or bool(issues),
                checklist_statuses_compared=False,
                note='문서 전체 체크리스트와 부분 페이지의 기재 상태는 직접 비교하지 않습니다. 수동 확인 전 계산 입력을 변경하지 마세요.')
