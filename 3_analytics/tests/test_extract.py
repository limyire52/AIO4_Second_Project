"""제품 코드와 분리된 M3 검증. 가상 개인정보만 사용한다."""
import importlib.util
import json
import os
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfWriter

ROOT = Path(__file__).resolve().parents[2]


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


m3 = load(ROOT / "3_analytics/extract.py", "test_m3_extract")
contracts = load(ROOT / "1_agent_backend/schemas/contracts.py", "test_contracts")
contracts.ToolResponse.model_rebuild(_types_namespace=vars(contracts))


def blank_pdf(path, pages=1, password=None):
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(595, 842)
    if password:
        writer.encrypt(password)
    writer.write(path)


def assert_contract(result):
    contracts.ToolResponse.model_validate(result)
    assert set(result) == {"status", "data", "sources", "missing_inputs", "error"}


def test_actual_korean_pdf():
    path = Path(__file__).parent / "fixtures/contract.pdf"
    result = m3.extract_document_facts("f_test", str(path))
    assert_contract(result)
    assert result["status"] == "success"
    assert result["data"]["kind"] == "contract"
    facts = {f["field"]: f for f in result["data"]["facts"]}
    assert facts["monthly_salary"]["value"] == "2500000"
    assert facts["work_hours"]["value"] == "09:00~18:00"
    assert facts["contract_period"]["page"] == 2
    assert facts["contract_period"]["value"] == "2026-01-01~2026-12-31"
    assert result["data"]["masked"] is True
    assert result["data"]["privacy_review_required"] is True
    payload = json.dumps(result, ensure_ascii=False)
    assert "홍길동" not in payload and "900101-1234567" not in payload
    assert "2500000" in payload


def test_names_and_identifiers_across_pages():
    original = ["성명: 홍길동\n주민번호: 900101-1234567\n휴대폰: 010-1234-5678\n계좌번호: 123456789012\n이메일: dummy@example.com\n주소: 서울시 가상구 테스트로 1",
                "홍길동\n월급: 250만원\n계약기간: 2026-01-01~2026-12-31"]
    masked = "\n".join(m3._mask_pages(original))
    for private in ("홍길동", "900101", "010-1234", "123456789012", "dummy@", "서울시"):
        assert private not in masked
    assert "월급: 250만원" in masked
    assert "2026-01-01~2026-12-31" in masked


def test_payslip_fields_and_no_assumed_values():
    result = m3._result(["급여명세서\n기본급 2,500,000원\n실지급액 2,300,000원\n귀속월 2026-11"], ["text"], [])
    assert_contract(result)
    assert result["data"]["kind"] == "payslip"
    assert {f["field"] for f in result["data"]["facts"]} == {"base_salary", "net_pay", "payment_period"}
    assert result["sources"] == []


def test_alias_values_keep_source_and_common_contract():
    text='근로계약서\n본봉 : 2,400,000원\n잔업대\n30만원\n심야대: 100,000원\n특근대:200000원\n새참:12:00~13:00'
    result=m3._result([text],['text'],[])
    assert_contract(result)
    facts={f['field']:f for f in result['data']['facts']}
    assert facts['base_salary']['value']=='2400000'
    assert facts['overtime_pay']['value']=='300000'
    assert facts['night_pay']['value']=='100000'
    assert facts['holiday_pay']['value']=='200000'
    assert facts['break_time']['value']=='12:00~13:00'
    assert all(f['needs_review'] and f['page']==1 for f in facts.values())
    assert facts['base_salary']['raw_text']=='본봉 : 2,400,000원'
    assert any('연장·휴일' in w for w in result['data']['warnings'])
    assert any('자유롭게' in w for w in result['data']['warnings'])


def test_aliases_do_not_invent_merge_overwrite_or_read_other_labels():
    result=m3._result(['기본급 2500000원\n본봉:2400000원\n새참 지급 없음\n식대 100000원'],['text'],[])
    facts=result['data']['facts']
    assert {f['value'] for f in facts if f['field']=='base_salary'}=={'2500000','2400000'}
    assert all(f['needs_review'] for f in facts)
    assert not any(f['field']=='break_time' for f in facts)
    assert any('여러 값' in w for w in result['data']['warnings'])
    result=m3._result(['기본급 2400000원\n본봉 240만원'],['text'],[])
    assert len(result['data']['facts'])==1
    assert m3._facts(['본봉 2400000원 (미적용)\n종전 잔업대 300000원'],['text'])==[]
    assert m3._facts(['가본봉 2400000원\n본봉\n식대 100000원'],['text'])==[]


def test_alias_masking_pages_and_ocr_review_are_preserved():
    result=m3._result(['성명: 홍길동\n본봉 240만원','홍길동\n특근수당 100000원'],['text','ocr'],[])
    assert '홍길동' not in json.dumps(result,ensure_ascii=False)
    assert result['data']['facts'][1]['page']==2
    assert result['data']['facts'][1]['extraction_method']=='ocr'
    assert result['data']['facts'][1]['needs_review']


def _ocr_token(index,text,x,y,width=90,score=.99):
    return {'id':index,'text':text,'box':[[x,y],[x+width,y],[x+width,y+20],[x,y+20]],'confidence':score}


def test_spatial_connection_uses_rows_and_removes_private_token_text():
    tokens=[_ocr_token(0,'기본급',10,80),_ocr_token(1,'2,400,000원',200,80,120),
            _ocr_token(2,'300,000원',200,130),_ocr_token(3,'홍길동',10,10)]
    result=m3._result(['성명: 홍길동\n기본급\n월 고정\n2,400,000원\n300,000원'],['ocr'],[],
        source_locations=[{'page':1,'ocr_tokens':tokens}])
    assert_contract(result)
    assert [(f['field'],f['value']) for f in result['data']['facts']]==[('base_salary','2400000')]
    position=result['data']['source_locations'][0]
    assert position['table_links'][0]['status']=='linked'
    assert position['table_links'][0]['value_token_id']==1
    assert all('text' not in t for t in position['ocr_tokens'])
    assert '홍길동' not in json.dumps(result,ensure_ascii=False)
    assert result['data']['facts'][0]['needs_review']


def test_spatial_ambiguity_low_score_and_conflict_do_not_auto_select():
    tokens=[_ocr_token(0,'기본급',10,80),_ocr_token(1,'2400000원',200,80),_ocr_token(2,'100000원',400,80)]
    result=m3._result(['기본급\n메모'],['ocr'],[],source_locations=[{'page':1,'ocr_tokens':tokens}])
    assert not result['data']['facts']
    link=result['data']['source_locations'][0]['table_links'][0]
    assert link['status']=='needs_review' and 'value_token_id' not in link
    assert len(link['candidates'])==2
    tokens=tokens[:2];tokens[1]['confidence']=.6
    result=m3._result(['기본급 2500000원'],['ocr'],[],source_locations=[{'page':1,'ocr_tokens':tokens}])
    assert {f['value'] for f in result['data']['facts']}=={'2500000','2400000'}
    assert all(f['needs_review'] for f in result['data']['facts'])
    reasons=result['data']['source_locations'][0]['table_links'][0]['reasons']
    assert any('0.85' in reason for reason in reasons)
    assert any('기존' in reason for reason in reasons)


def test_spatial_money_header_disambiguates_columns_and_negative_row_is_excluded():
    tokens=[_ocr_token(0,'기본급',10,80),_ocr_token(1,'2400000원',200,80),
        _ocr_token(2,'100000원',400,80),_ocr_token(3,'약정 금액',180,30,150)]
    result=m3._result(['메모'],['ocr'],[],source_locations=[{'page':1,'ocr_tokens':tokens}])
    assert result['data']['facts'][0]['value']=='2400000'
    tokens.append(_ocr_token(4,'미적용',520,80))
    result=m3._result(['메모'],['ocr'],[],source_locations=[{'page':1,'ocr_tokens':tokens}])
    assert not result['data']['facts']
    assert result['data']['source_locations'][0]['table_links'][0]['status']=='excluded'


def test_ocr_pages_keep_numbers(tmp_path, monkeypatch):
    path = tmp_path / "scan.pdf"
    blank_pdf(path, 2)
    calls = []

    def recognize(path, number):
        calls.append(number)
        return "급여명세서 기본급 2500000원" if number == 2 else ""

    monkeypatch.setattr(m3, "_ocr_page", recognize)
    result = m3.extract_document_facts("f_scan", str(path))
    assert result["status"] == "success"
    assert calls == [1, 2]
    fact = result["data"]["facts"][0]
    assert fact["page"] == 2 and fact["needs_review"]
    assert fact["extraction_method"] == "ocr"
    assert result["missing_inputs"]


def test_text_pages_do_not_call_ocr(monkeypatch):
    def fail(*args):
        raise AssertionError("텍스트 페이지에 OCR 호출")

    monkeypatch.setattr(m3, "_ocr_page", fail)
    result = m3.extract_document_facts("f_text", str(Path(__file__).parent / "fixtures/contract.pdf"))
    assert result["status"] == "success"


def test_ocr_failure_is_error_not_empty(tmp_path, monkeypatch, caplog):
    path = tmp_path / "private_name.pdf"
    blank_pdf(path)

    def fail(*args):
        raise RuntimeError("홍길동 900101-1234567 private_name.pdf")

    monkeypatch.setattr(m3, "_ocr_page", fail)
    result = m3.extract_document_facts("f_fail", str(path))
    assert_contract(result)
    assert result["status"] == "error"
    assert result["data"]["pages"] == 1
    assert "홍길동" not in caplog.text + json.dumps(result, ensure_ascii=False)
    assert "private_name" not in caplog.text


@pytest.mark.parametrize("file_id,file_path,status", [
    ("f_1", None, "missing_input"), ("", None, "error"),
    ("f_1", "https://example.com/test.pdf", "error"),
    ("f_1", "does-not-exist.pdf", "error"),
    (None, None, "error"),
])
def test_input_contract(file_id, file_path, status):
    result = m3.extract_document_facts(file_id, file_path)
    assert_contract(result)
    assert result["status"] == status
    assert result["data"] == {}


def test_encrypted_and_invalid_and_oversized(tmp_path):
    path = tmp_path / "locked.pdf"
    blank_pdf(path, password="dummy")
    assert m3.extract_document_facts("f", str(path))["status"] == "error"
    path.write_bytes(b"%PDF-1.7 invalid")
    assert m3.extract_document_facts("f", str(path))["status"] == "error"
    with path.open("wb") as output:
        output.truncate(20 * 1024 * 1024 + 1)
    assert "20MB" in m3.extract_document_facts("f", str(path))["error"]


def test_empty_and_unknown_and_invalid_date():
    result = m3._result([""], ["ocr"], [])
    assert result["status"] == "empty" and result["error"] is None
    result = m3._result(["프로젝트 평가서"], ["text"], [])
    assert result["status"] == "empty"
    assert result["data"]["kind"] == "unknown"
    assert m3._result(["급여명세서 귀속월 2026-99"], ["text"], [])["data"]["facts"] == []


def test_actual_m1_tool_registry():
    tools = load(ROOT / "1_agent_backend/agent/tools.py", "test_m1_tools").get_registered_tools()
    result = tools["extract_document_facts"]("f", str(Path(__file__).parent / "fixtures/contract.pdf"))
    assert_contract(result)
    assert result["status"] == "success"


@pytest.mark.skipif(os.getenv("RUN_OCR_INTEGRATION") != "1", reason="실제 모델 다운로드 필요")
def test_real_korean_scan(tmp_path):
    path = tmp_path / "scan.pdf"
    with Image.new("RGB", (1600, 700), "white") as image:
        draw = ImageDraw.Draw(image)
        font = ImageFont.truetype("C:/Windows/Fonts/malgun.ttf", 60)
        for y, text in [(70, "근로계약서"), (220, "성명: 홍길동"), (370, "월급 2500000원")]:
            draw.text((70, y), text, font=font, fill="black")
        image.save(path, "PDF", resolution=144)
    result = m3.extract_document_facts("f_ocr", str(path))
    assert result["status"] == "success", result["error"]
    assert result["data"]["kind"] == "contract"
    assert result["data"]["facts"][0]["value"] == "2500000"
    assert result["data"]["facts"][0]["needs_review"] is True
