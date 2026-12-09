"""문서 기재 확인과 법적 판단이 섞이지 않는지 검사한다."""
import hashlib
import json
from pathlib import Path

import pytest

from test_extract import ROOT, load, m3, assert_contract

checker = load(ROOT / "3_analytics/document_check.py", "test_contract_checker")


def check(text, methods=None, failures=None):
    pages = text if isinstance(text, list) else [text]
    review = checker.check_contract(pages, methods or ["text"] * len(pages), "contract", failures or [])
    return {item["field"]: item for item in review["items"]}


def test_present_missing_blank_are_distinct():
    items = check("근로계약서\n근무장소: 본사 사무실\n업무내용: _____\n근무시간: 09:00~18:00")
    assert items["workplace"]["status"] == "present"
    assert items["job_description"]["status"] == "blank"
    assert items["annual_leave"]["status"] == "missing"
    assert items["work_hours"]["evidence"][0]["page"] == 1
    assert items["workplace"]["reference_section"] == "2"


@pytest.mark.parametrize("line,field", [
    ("근무장소:", "workplace"),
    ("계약기간: 년 월 일부터 년 월 일까지", "contract_period"),
    ("근로계약기간은 년 월 일부터 년 월 일까지로 한다.", "contract_period"),
    ("소정근로시간: 시 분부터 시 분까지", "work_hours"),
    ("월급: ______원", "wage_amount"),
])
def test_unfilled_placeholders(line, field):
    assert check("근로계약서\n" + line)[field]["status"] == "blank"


def test_no_cross_field_bleeding():
    items = check("근로계약서\n근무장소:\n업무내용: 사무보조\n임금지급일: 매월 25일\n휴일근로수당: 100000원")
    assert items["workplace"]["status"] == "blank"
    assert items["job_description"]["status"] == "present"
    assert items["wage_amount"]["status"] == "missing"
    assert items["holidays"]["status"] == "missing"


def test_official_label_qualifiers_and_garbled_values():
    items = check("근로계약서\n4. 근무장소 및 업무내용\n○ 근무장소(부서):\n○ 업무 내용: [판독불가]")
    assert items["workplace"]["status"] == "blank"
    assert items["job_description"]["status"] == "unreadable"


def test_next_line_and_inline_break_and_spacing():
    items = check("근로계약서\n근 무 장 소:\n본사 2층\n소정근로시간: 09:00~18:00 (휴게시간: 12:00~13:00)")
    assert items["workplace"]["status"] == "present"
    assert items["break_time"]["status"] == "present"
    assert "본사" in items["workplace"]["evidence"][0]["raw_text"]


def test_reference_and_unchecked_options_need_review():
    items = check("근로계약서\n휴일: 취업규칙에 따름\n지급방법: 현금( ) 계좌( )\n근로계약서 교부: 교부함")
    assert all(items[key]["status"] == "needs_review" for key in ("holidays", "payment_method", "document_delivery"))


@pytest.mark.parametrize("pages,methods,failures", [
    (["근로계약서", ""], ["text", "ocr"], []),
    (["근로계약서 �"], ["text"], []),
    (["근로계약서"], ["ocr"], []),
    (["근로계약서"], ["text"], ["OCR 실패"]),
])
def test_unreadable_is_not_missing(pages, methods, failures):
    assert check(pages, methods, failures)["workplace"]["status"] == "unreadable"


def test_readable_evidence_on_ocr_still_requires_review():
    item = check("근로계약서\n근무장소: 본사", ["ocr"])["workplace"]
    assert item["status"] == "present"
    assert item["needs_review"] is True


def test_payslip_and_unknown_are_not_contracts():
    payslip = checker.check_contract(["급여명세서"], ["text"], "payslip", [])
    assert not payslip["applied"] and payslip["items"] == []
    unknown = checker.check_contract([""], ["ocr"], "unknown", [])
    assert unknown["document_status"] == "unreadable"
    assert not unknown["applied"]


def test_shared_contract_facts_and_masking_preserved():
    result = m3.extract_document_facts("f", str(Path(__file__).parent / "fixtures/contract.pdf"))
    assert_contract(result)
    assert result["sources"] == []
    assert {f["field"]: f["value"] for f in result["data"]["facts"]}["monthly_salary"] == "2500000"
    review = result["data"]["contract_review"]
    assert review["legal_judgment_performed"] is False
    assert review["review_type"] == "document_completeness"
    assert "홍길동" not in json.dumps(review, ensure_ascii=False)


def test_reference_is_moel_general_contract_with_verified_snapshots():
    meta = checker._source()
    assert meta["url"] == "https://www.moel.go.kr/policy/policydata/view.do?bbs_seq=20250300356"
    assert meta["last_checked_on"] == "2026-12-07"
    for asset in meta["files"]:
        path = ROOT / "3_analytics/reference" / asset["path"]
        assert hashlib.sha256(path.read_bytes()).hexdigest() == asset["sha256"]
    assert meta["latest_check"]["attachment_url"].startswith("https://www.moel.go.kr/")
    assert meta["effective_date"] is None


def test_general_contract_additions_and_indefinite_contract():
    items = check("근로계약서\n근로개시일: 2026년 1월 1일\n상여금: 없음\n기타급여(제수당 등): 식대 100000원\n사회보험 적용여부(해당란에 체크)\n□ 고용보험 □ 산재보험 □ 국민연금 □ 건강보험")
    assert items["contract_period"]["status"] == "present"
    assert items["bonus"]["status"] == "present"
    assert items["allowances"]["status"] == "present"
    assert items["social_insurance"]["status"] == "needs_review"
    assert "□" in items["social_insurance"]["evidence"][0]["raw_text"]
    assert items["social_insurance"]["reference_section"] == "8"


def test_obsolete_and_duplicate_sources_are_removed():
    folder = ROOT / "3_analytics/reference"
    for name in ("source.json","standard_contract_lawgo.pdf","standard_contract_lawgo.txt",
                 "general_contract_source.json","general_contract_moel.html","general_contract_moel.txt"):
        assert not (folder / name).exists()


def test_actual_2025_forms_have_verifiable_sections_and_chunks():
    folder = ROOT / "3_analytics/reference"
    catalog = json.loads((folder / "contract_forms_catalog.json").read_text(encoding="utf-8"))
    assert len(catalog["forms"]) == 6
    for asset in catalog["files"]:
        assert hashlib.sha256((folder / asset["path"]).read_bytes()).hexdigest() == asset["sha256"]
    lines = (folder / "contract_forms_moel_2025.txt").read_text(encoding="utf-8").splitlines()
    for form in catalog["forms"]:
        if form["document_kind"] != "contract":
            continue
        text = "\n".join(lines[form["paragraph_start"]-1:form["paragraph_end"]])
        review = checker.check_contract([text],["text"],"contract",[])
        assert review["template_profile"] == form["id"]
        assert review["template_selection_requires_confirmation"] is True
        items = {item["field"]:item for item in review["items"]}
        assert items["wage_amount"]["status"] == "blank"
        assert items["workplace"]["status"] == "blank"
        assert items["document_delivery"]["reference_section"] == {"minor":"10","part_time":"8"}.get(form["id"],"9")
    chunks = [json.loads(line) for line in (folder / "template_chunks.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(chunks) == 61
    assert len({c["chunk_id"] for c in chunks}) == len(chunks)
    for chunk in chunks:
        assert chunk["text"] == "\n".join(lines[chunk["paragraph_start"]-1:chunk["paragraph_end"]])
        assert chunk["page"] is None and chunk["legal_rule"] is False


def test_part_time_and_minor_extra_fields_are_not_general_obligations():
    text = "단시간근로자 표준근로계약서\n4. 근로일 및 근로일별 근로시간\n월요일 09:00~13:00\n초과근로에 대한 가산임금률: %"
    items = check(text)
    assert items["daily_schedule"]["status"] == "needs_review"
    assert items["extra_work_rate"]["status"] == "blank"
    assert "daily_schedule" not in check("근로계약서\n근무장소: 본사")
    items = check("연소근로자(18세 미만인 자) 표준근로계약서\n가족관계기록사항에 관한 증명서 제출 여부:\n친권자 또는 후견인의 동의서 구비 여부:")
    assert items["family_certificate"]["status"] == "blank"
    assert items["guardian_consent"]["status"] == "blank"


def test_ambiguous_multiple_types_do_not_select_one_arbitrarily():
    review = checker.check_contract(["단시간근로자 표준근로계약서\n건설일용근로자 표준근로계약서"],["text"],"contract",[])
    assert review["template_profile"] == "general"
    assert len(review["template_candidates"]) == 2
