"""제품 코드와 분리된 M3 검증. 가상 개인정보만 사용한다."""
import importlib.util
import json
import os
from pathlib import Path

import pytest
from PIL import Image, ImageDraw, ImageFont
from pypdf import PdfWriter

ROOT = Path(__file__).resolve().parents[2]


def load(path, name, isolated=False):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if path.name == 'extract.py' and not isolated:
        # 페이지·OCR 예외를 monkeypatch하는 단위 테스트는 읽기 본체를 같은 프로세스에서 실행한다.
        # 실제 격리·시간 제한·잠금은 아래 isolated=True 테스트와 CLI 테스트에서 별도 검증한다.
        module._run_basic_worker = lambda request, config: module._extract_with_backend(request.file_id, request.file_path)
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


def _isolated_basic(tmp_path, monkeypatch, timeout=3, slots=1):
    module = load(ROOT / '3_analytics/extract.py', 'test_isolated_basic', isolated=True)
    config = dict(timeout=timeout, slots=slots, work_dir=tmp_path / 'work')
    monkeypatch.setattr(module, '_basic_configuration', lambda: config)
    return module, config


def _slow_basic_command(path, marker, ocr_first=False):
    """실제 프로세스 안에서 OCR만 지연시켜 페이지 체크포인트와 강제 종료를 검증한다."""
    import sys

    script = (
        'import importlib.util,time\nfrom pathlib import Path\n'
        f's=importlib.util.spec_from_file_location("live_basic",{str(ROOT / "3_analytics/extract.py")!r})\n'
        'm=importlib.util.module_from_spec(s);s.loader.exec_module(m)\n'
        'def slow(*args):\n'
        + (' if args[1]==1:\n'
           '  return m._format_readers().OCRText("근로계약서\\n근로자 성명: 홍길동\\n월급 2500000원",[],[100,200])\n' if ocr_first else '') +
        f' Path({str(marker)!r}).write_text("started",encoding="utf-8")\n'
        ' time.sleep(30)\n return ""\n'
        'm._ocr_page=slow\n'
        f'm._basic_worker("f_timeout",{str(path)!r})\n'
    )
    return [sys.executable, '-X', 'utf8', '-B', '-c', script]


def test_basic_timeout_preserves_completed_ocr_fact_and_location(tmp_path, monkeypatch):
    path = tmp_path / 'ocr-partial.pdf'
    blank_pdf(path, 2)
    module, _ = _isolated_basic(tmp_path, monkeypatch)
    monkeypatch.setattr(module, '_basic_command', lambda request: _slow_basic_command(path, tmp_path / 'started', ocr_first=True))
    result = module.extract_document_facts('f_ocr_timeout', str(path))
    assert_contract(result)
    assert result['status'] == 'error' and '시간 초과' in result['error']
    fact = result['data']['facts'][0]
    assert fact['value'] == '2500000' and fact['page'] == 1
    assert fact['extraction_method'] == 'ocr' and fact['needs_review']
    assert result['data']['source_locations'][0]['image_size'] == [100, 200]
    assert '홍길동' not in json.dumps(result, ensure_ascii=False)


def test_basic_two_slots_allow_one_available_and_reject_when_full(tmp_path, monkeypatch):
    module, config = _isolated_basic(tmp_path, monkeypatch, timeout=5, slots=2)
    runtime = module._basic_runtime()
    path = str(Path(__file__).parent / 'fixtures/contract.pdf')
    with runtime.exclusive_job(config['work_dir'] / 'slot-0'):
        assert module.extract_document_facts('f_slot_1', path)['status'] == 'success'
        with runtime.exclusive_job(config['work_dir'] / 'slot-1'):
            result = module.extract_document_facts('f_full', path)
            assert result['status'] == 'error' and '슬롯' in result['error']


def test_basic_actual_timeout_preserves_masked_pdf_checkpoint_and_kills_worker(tmp_path, monkeypatch):
    from pypdf import PdfReader
    import subprocess
    import time

    path = tmp_path / 'partial.pdf'
    with PdfReader(str(Path(__file__).parent / 'fixtures/contract.pdf')) as reader:
        writer = PdfWriter()
        writer.add_page(reader.pages[0])
        writer.add_blank_page(595, 842)
        writer.write(path)
    module, config = _isolated_basic(tmp_path, monkeypatch)
    marker = tmp_path / 'ocr-started'
    monkeypatch.setattr(module, '_basic_command', lambda request: _slow_basic_command(path, marker))
    original_popen, processes = subprocess.Popen, []

    def record(*args, **kwargs):
        process = original_popen(*args, **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(subprocess, 'Popen', record)
    started = time.monotonic()
    result = module.extract_document_facts('f_partial', str(path))
    assert time.monotonic() - started < 15
    assert marker.is_file() and processes[0].poll() is not None
    assert_contract(result)
    assert result['status'] == 'error' and '시간 초과' in result['error']
    assert result['data']['pages'] == 2
    assert any(f['field'] == 'monthly_salary' and f['value'] == '2500000' for f in result['data']['facts'])
    assert all(f['page'] == 1 for f in result['data']['facts'])
    assert any('2쪽' in item for item in result['missing_inputs'])
    payload = json.dumps(result, ensure_ascii=False)
    assert all(private not in payload for private in ['홍길동', '900101-1234567'])
    with module._basic_runtime().exclusive_job(config['work_dir'] / 'slot-0'):
        pass  # 강제 종료 이후 슬롯이 반환된다.


def test_basic_cross_process_busy_and_slot_release(tmp_path, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import subprocess
    import sys
    import time

    path = tmp_path / 'waiting.pdf'
    blank_pdf(path)
    module, config = _isolated_basic(tmp_path, monkeypatch, timeout=5)
    marker = tmp_path / 'ocr-started'
    monkeypatch.setattr(module, '_basic_command', lambda request: _slow_basic_command(path, marker))
    script = (
        'import importlib.util,json\nfrom pathlib import Path\n'
        f's=importlib.util.spec_from_file_location("competitor",{str(ROOT / "3_analytics/extract.py")!r})\n'
        'm=importlib.util.module_from_spec(s);s.loader.exec_module(m)\n'
        f'm._basic_configuration=lambda:dict(timeout=3,slots=1,work_dir=Path({str(config["work_dir"])!r}))\n'
        f'print(json.dumps(m.extract_document_facts("f_busy",{str(path)!r})))\n'
    )
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(module.extract_document_facts, 'f_running', str(path))
        deadline = time.monotonic() + 4
        while not marker.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        assert marker.exists()
        completed = subprocess.run([sys.executable, '-X', 'utf8', '-B', '-c', script],
                                   capture_output=True, text=True, encoding='utf-8', timeout=3)
        busy = json.loads(completed.stdout)
        assert_contract(busy)
        assert busy['status'] == 'error' and '슬롯' in busy['error'] and busy['data'] == {}
        interrupted = pending.result(timeout=12)
    assert '시간 초과' in interrupted['error'] and interrupted['data'] == {}
    monkeypatch.undo()
    normal = load(ROOT / '3_analytics/extract.py', 'test_after_busy', isolated=True)
    monkeypatch.setattr(normal, '_basic_configuration', lambda: config)
    result = normal.extract_document_facts('f_after', str(Path(__file__).parent / 'fixtures/contract.pdf'))
    assert result['status'] == 'success'


@pytest.mark.parametrize('timeout,slots', [('0', '2'), ('1801', '2'), ('120', '0'), ('120', '9'), ('abc', '2')])
def test_basic_invalid_runtime_config_is_error(monkeypatch, timeout, slots):
    module = load(ROOT / '3_analytics/extract.py', 'test_config_basic', isolated=True)
    monkeypatch.setenv('M3_BASIC_TIMEOUT_SECONDS', timeout)
    monkeypatch.setenv('M3_BASIC_MAX_CONCURRENT', slots)
    result = module.extract_document_facts('f_config', str(Path(__file__).parent / 'fixtures/contract.pdf'))
    assert_contract(result)
    assert result['status'] == 'error' and result['data'] == {}


def test_basic_progress_frames_ignore_unfinished_or_unvalidated_output():
    module = load(ROOT / '3_analytics/extract.py', 'test_frames_basic', isolated=True)
    safe = m3._result(['근로계약서\n월급 2500000원'], ['text'], [])
    payload = '\n'.join(['third-party output', json.dumps(dict(type='progress', response=safe)),
                         '{"type":"progress","response":'])
    last, final = module._read_basic_frames(payload)
    assert last == safe and final is None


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


@pytest.mark.parametrize('label,name',[
    ('근로자 성명','홍길동'),('근로자성명','김샘플'),
    ('근로자\n성명','이테스트'),('근로자 성명\n','박가상'),
    ('근로자(을) 성명','정가상'),('근로자 성명(을)','조샘플'),
    ('대표자 성명','최가상'),('직원 이름','윤가상'),
    ('근로자 성명','John Smith'),('사용자 성명','이샘플'),
])
def test_compound_name_labels_mask_response_evidence_and_other_pages(label,name,caplog,capsys):
    pages=['급여명세서\n기본급: 2500000원 | '+label+': '+name,
           '성명: '+name+'\n실지급액: 2300000원']
    result=m3._result(pages,['text','ocr'],[])
    assert_contract(result)
    payload=json.dumps(result,ensure_ascii=False)
    assert name not in payload
    assert name not in '\n'.join(m3._mask_pages(pages))
    assert '[이름]' in payload
    if label=='근로자 성명':
        assert '근로자 성명' in payload
    assert {f['field']:f['value'] for f in result['data']['facts']}=={
        'base_salary':'2500000','net_pay':'2300000'}
    assert result['data']['facts'][1]['needs_review'] is True
    assert result['data']['masked'] is True and result['data']['privacy_review_required'] is True
    captured=capsys.readouterr()
    assert name not in caplog.text+captured.out+captured.err


def test_compound_name_without_second_name_label_masks_later_page():
    pages=['근로계약서\n근로자 성명: 홍길동','업무내용: 홍길동 담당 업무\n월급 250만원']
    result=m3._result(pages,['text','text'],[])
    assert '홍길동' not in json.dumps(result,ensure_ascii=False)
    assert result['data']['facts'][0]['value']=='2500000'


@pytest.mark.parametrize('following',['기본급: 2400000원','월급 250만원','본봉 240만원'])
def test_blank_compound_name_does_not_mask_labels_or_normal_amounts(following):
    text='근로계약서\n근로자 성명:\n'+following+'\n근무시간 09:00~18:00'
    masked=m3._mask_pages([text])[0]
    assert '근로자 성명:' in masked
    assert following in masked
    result=m3._result([text],['text'],[])
    assert len(result['data']['facts'])==2


def test_compound_names_are_not_reintroduced_from_ocr_tokens():
    name='홍길동'
    tokens=[_ocr_token(0,'근로자 성명:',10,10),_ocr_token(1,name,200,10),
            _ocr_token(2,'기본급',10,80),_ocr_token(3,'2400000원',200,80)]
    result=m3._result(['급여명세서\n근로자 성명: '+name+'\n기본급\n메모\n2400000원'],['ocr'],[],
        source_locations=[{'page':1,'ocr_tokens':tokens}])
    assert name not in json.dumps(result,ensure_ascii=False)
    assert result['data']['facts'][0]['value']=='2400000'
    assert all('text' not in t for t in result['data']['source_locations'][0]['ocr_tokens'])


def test_payslip_fields_and_no_assumed_values():
    result = m3._result(["급여명세서\n기본급 2,500,000원\n실지급액 2,300,000원\n귀속월 2026-11"], ["text"], [])
    assert_contract(result)
    assert result["data"]["kind"] == "payslip"
    assert {f["field"] for f in result["data"]["facts"]} == {"base_salary", "net_pay", "payment_period"}
    assert result["sources"] == []


@pytest.mark.parametrize('label', ['보너스','상여','정기상여금','명절상여금','특별상여금','정기 상여금'])
def test_bonus_synonyms_keep_evidence_and_require_confirmation(label):
    result = m3._result(['급여명세서\n' + label + ' 100000원'], ['text'], [])
    assert_contract(result)
    fact = next(f for f in result['data']['facts'] if f['field']=='bonus')
    assert fact['value']=='100000' and fact['needs_review']
    assert label in fact['raw_text'] and fact['unit']=='원'


@pytest.mark.parametrize('label', ['보너스','상여','상여금'])
@pytest.mark.parametrize('context,expected', [('미적용',False),('종전',False),('미지급',True)])
def test_bonus_synonyms_respect_existing_amount_context(label,context,expected):
    result=m3._result(['급여명세서\n'+context+' '+label+' 100000원'],['text'],[])
    assert any(f['field']=='bonus' for f in result['data']['facts']) is expected


@pytest.mark.parametrize('label', ['점심시간','점심 시간','중식시간','식사시간'])
@pytest.mark.parametrize('value,field', [('12:00~13:00','break_time'),('60분','break_minutes')])
def test_meal_time_synonyms_are_break_candidates_only(label,value,field):
    result=m3._result(['근로계약서\n'+label+' '+value],['text'],[])
    fact=next(f for f in result['data']['facts'] if f['field']==field)
    assert fact['needs_review'] and label in fact['raw_text']
    assert not any(f['field']=='work_hours' for f in result['data']['facts'])


def test_ambiguous_bonus_and_meal_words_do_not_invent_values():
    result=m3._result(['근로계약서\n보너스 지급 여부 미정\n점심시간 업무 지시\n성과급 100000원\n식대 10000원'],['text'],[])
    assert not any(f['field'] in ('bonus','break_time','break_minutes') for f in result['data']['facts'])


def test_bonus_ocr_alias_keeps_masking_and_numeric_cell():
    tokens=[_ocr_token(0,'보너스',10,60),_ocr_token(1,'100000원',200,60)]
    result=m3._result(['급여명세서\n근로자 성명: 홍길동\n보너스\n메모\n100000원'],['ocr'],[],
                      source_locations=[dict(page=1,ocr_tokens=tokens)])
    fact=next(f for f in result['data']['facts'] if f['field']=='bonus')
    assert fact['value']=='100000' and fact['needs_review']
    assert '홍길동' not in json.dumps(result,ensure_ascii=False)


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


@pytest.mark.parametrize('label',['기본급','본봉'])
@pytest.mark.parametrize('template',[
    '미적용 {label}: 240만원','{label}: 240만원 (미적용)',
    '종전 {label} 240만원','과거 {label} 240만원',
    '변경 전 {label} 240만원','예시 {label} 240만원',
    '{label} 240만원은 적용하지 않는다','폐기 {label} 240만원',
    '종전\n{label}\n240만원',
])
def test_inactive_amounts_use_same_rules_for_standard_and_alias(label,template):
    result=m3._result(['근로계약서\n'+template.format(label=label)],['text'],[])
    assert_contract(result)
    assert result['status']=='empty' and not result['data']['facts']
    assert any('제외' in w for w in result['data']['warnings'])


@pytest.mark.parametrize('label',['기본급','본봉'])
@pytest.mark.parametrize('state',['미지급','미정산','체불','종전 미지급','과거 미정산'])
def test_unpaid_historical_amounts_are_preserved_for_review(label,state):
    result=m3._result(['급여명세서\n'+state+' '+label+': 240만원'],['text'],[])
    assert_contract(result)
    assert result['status']=='success'
    assert [(f['field'],f['value']) for f in result['data']['facts']]==[('base_salary','2400000')]
    assert result['data']['facts'][0]['needs_review']
    assert any('미지급·미정산' in w for w in result['data']['warnings'])


@pytest.mark.parametrize('separator',['\n',' | ','; ', ', ', ' '])
def test_past_and_current_amount_contexts_do_not_bleed(separator):
    text='근로계약서\n종전 기본급 240만원'+separator+'현재 본봉 250만원'
    result=m3._result([text],['text'],[])
    assert [(f['field'],f['value']) for f in result['data']['facts']]==[('base_salary','2500000')]


@pytest.mark.parametrize('label',['기본급','본봉'])
@pytest.mark.parametrize('note',['미적용 아님','미적용이 아님','예시가 아님','적용 여부 확인 필요','기존'])
def test_ambiguous_or_negated_exclusion_keeps_amount_candidate(label,note):
    result=m3._result(['근로계약서\n'+label+' 240만원 ('+note+')'],['text'],[])
    assert result['data']['facts'][0]['value']=='2400000'
    assert result['data']['facts'][0]['needs_review']


@pytest.mark.parametrize('label',['기본급','본봉'])
@pytest.mark.parametrize('note',['미적용','종전','미지급','과거 미지급'])
def test_spatial_amount_context_does_not_reintroduce_inactive_or_drop_unpaid(label,note):
    tokens=[_ocr_token(0,label,10,80),_ocr_token(1,'240만원',200,80),_ocr_token(2,note,400,80)]
    result=m3._result(['근로계약서\n'+label+' 240만원 ('+note+')'],['ocr'],[],
        source_locations=[{'page':1,'ocr_tokens':tokens}])
    assert_contract(result)
    links=result['data']['source_locations'][0]['table_links']
    if '미지급' in note:
        assert result['data']['facts'][0]['value']=='2400000'
        assert result['data']['facts'][0]['needs_review']
        assert links[0]['status']=='needs_review'
    else:
        assert result['status']=='empty' and not result['data']['facts']
        assert links[0]['status']=='excluded'


@pytest.mark.parametrize('label',['기본급','본봉'])
@pytest.mark.parametrize('note',['종전','미지급','과거 미지급'])
def test_spatial_context_on_previous_line_cannot_bypass_text_exclusion(label,note):
    tokens=[_ocr_token(0,note,10,30),_ocr_token(1,label,10,80),_ocr_token(2,'240만원',200,80)]
    result=m3._result(['근로계약서\n'+note+'\n'+label+'\n240만원'],['ocr'],[],
        source_locations=[{'page':1,'ocr_tokens':tokens}])
    if note=='종전':
        assert result['status']=='empty' and not result['data']['facts']
        assert result['data']['source_locations'][0]['table_links'][0]['status']=='excluded'
    else:
        assert result['status']=='success'
        assert result['data']['facts'][0]['value']=='2400000'
        assert result['data']['facts'][0]['needs_review']


@pytest.mark.parametrize('note',['미적용','미지급'])
def test_spatial_status_in_separate_ocr_token_updates_same_candidate(note):
    tokens=[_ocr_token(0,'기본급',10,80),_ocr_token(1,'240만원',200,80),_ocr_token(2,note,400,80)]
    result=m3._result(['근로계약서\n기본급\n240만원\n'+note],['ocr'],[],
        source_locations=[{'page':1,'ocr_tokens':tokens}])
    if note=='미적용':
        assert result['status']=='empty' and result['data']['facts']==[]
    else:
        assert result['data']['facts'][0]['value']=='2400000'
        assert result['data']['facts'][0]['needs_review']


def test_alias_masking_pages_and_ocr_review_are_preserved():
    result=m3._result(['성명: 홍길동\n본봉 240만원','홍길동\n특근수당 100000원'],['text','ocr'],[])
    assert '홍길동' not in json.dumps(result,ensure_ascii=False)
    assert result['data']['facts'][1]['page']==2
    assert result['data']['facts'][1]['extraction_method']=='ocr'
    assert result['data']['facts'][1]['needs_review']


@pytest.mark.parametrize('lines',[
    ['기본급 240만원','기본급 250만원'],
    ['본봉 240만원','본봉 250만원'],
    ['기본급 240만원','본봉 250만원'],
    ['월급 240만원','월 보수 250만원'],
    ['시급 10320원','시간당 임금 11000원'],
])
@pytest.mark.parametrize('separate_pages',[False,True])
def test_conflicting_money_preserves_every_value_and_source(lines,separate_pages):
    pages=lines if separate_pages else ['\n'.join(lines)]
    result=m3._result(pages,['text']*len(pages),[])
    assert_contract(result)
    facts=result['data']['facts']
    assert len(facts)==2 and len({f['value'] for f in facts})==2
    assert all(f['needs_review'] for f in facts)
    assert {f['raw_text'] for f in facts}==set(lines)
    assert {f['page'] for f in facts}==({1,2} if separate_pages else {1})
    assert all(f['extraction_method']=='text' for f in facts)
    assert sum('같은 항목에 여러 값' in w for w in result['data']['warnings'])==1
    assert not any(key in result['data'] for key in ('selected_value','selected_fact'))


def test_equal_money_formatting_and_different_fields_are_not_conflicts():
    result=m3._result(['기본급 250만원\n기본급 2,500,000.00원\n월급 300만원'],['text'],[])
    facts=result['data']['facts']
    assert len(facts)==3 and all(not f['needs_review'] for f in facts)
    assert not any('같은 항목에 여러 값' in w for w in result['data']['warnings'])
    assert len({f['value'] for f in facts if f['field']=='base_salary'})==2  # 원래 표기 값도 보존.


def test_cross_page_spatial_and_text_conflict_marks_all_candidates():
    positions=[{'page':2,'ocr_tokens':[_ocr_token(0,'기본급',10,80),_ocr_token(1,'250만원',200,80)]}]
    result=m3._result(['기본급 240만원','기본급\n메모\n250만원'],['text','ocr'],[],source_locations=positions)
    assert {f['value'] for f in result['data']['facts']}=={'2400000','2500000'}
    assert all(f['needs_review'] for f in result['data']['facts'])
    assert any('같은 항목에 여러 값' in w for w in result['data']['warnings'])


def test_excluded_past_amount_does_not_create_a_false_conflict():
    result=m3._result(['종전 기본급 240만원\n현재 기본급 250만원'],['text'],[])
    assert len(result['data']['facts'])==1 and result['data']['facts'][0]['value']=='2500000'
    assert result['data']['facts'][0]['needs_review'] is False
    assert not any('같은 항목에 여러 값' in w for w in result['data']['warnings'])


@pytest.mark.parametrize('label',[
    '연장근로시간','연장 근로시간','연장\n근로시간','연장 근로 시간',
    '연장근무시간','야간근로시간','휴일근로시간','초과근로시간',
    '잔업 근무시간','특근 근로시간','연장 소정근로시간','연장근로의 근로시간',
    '(연장) 근로시간','연장 : 근로시간',
])
@pytest.mark.parametrize('method',['text','ocr'])
def test_special_work_hours_are_not_general_work_hours(label,method):
    result=m3._result(['근로계약서\n'+label+': 18:00~20:00'],[method],[])
    assert_contract(result)
    assert result['status']=='empty'
    assert not any(f['field']=='work_hours' for f in result['data']['facts'])
    assert not any(f['field'] in {'overtime_hours','night_hours','holiday_hours'} for f in result['data']['facts'])
    assert any('일반 work_hours' in w for w in result['data']['warnings'])


@pytest.mark.parametrize('label',['근로시간','근무시간','출퇴근시간','소정근로시간',
    '소정 근로시간','근로 시간','소정\n근로시간'])
def test_normal_work_hours_are_preserved_with_complete_label(label):
    result=m3._result(['근로계약서\n'+label+': 09:00~18:00'],['text'],[])
    facts=result['data']['facts']
    assert len(facts)==1 and facts[0]['field']=='work_hours'
    assert facts[0]['value']=='09:00~18:00' and facts[0]['needs_review'] is False
    assert facts[0]['raw_text']==label+': 09:00~18:00'


def test_normal_and_special_hours_mixed_keep_only_general_schedule_and_break():
    pages=['근로계약서\n소정근로시간:09:00~18:00\n휴게시간:12:00~13:00',
           '연장 근로시간:18:00~20:00\n야간근무시간:22:00~23:00\n월급:250만원']
    result=m3._result(pages,['text','ocr'],[])
    facts=result['data']['facts']
    assert [(f['value'],f['page']) for f in facts if f['field']=='work_hours']==[('09:00~18:00',1)]
    assert next(f for f in facts if f['field']=='break_time')['value']=='12:00~13:00'
    assert next(f for f in facts if f['field']=='monthly_salary')['value']=='2500000'
    assert next(f for f in facts if f['field']=='monthly_salary')['needs_review']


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


@pytest.mark.parametrize('private,context',[
    ('9001011234567',''),
    ('900101-1234567',''),
    ('1234567890','계좌번호:\n'),
])
def test_spatial_masked_identifiers_never_return_as_money(private,context,caplog,capsys):
    from copy import deepcopy
    text='근로계약서\n월급\n'+context+private+'원'
    tokens=[_ocr_token(0,'월급',10,80),_ocr_token(1,private+'원',200,80,180)]
    positions=[{'page':1,'ocr_tokens':tokens}]
    original=deepcopy(positions)
    assert private not in m3._mask_pages([text])[0]
    result=m3._result([text],['ocr'],[],source_locations=positions)
    assert_contract(result)
    payload=json.dumps(result,ensure_ascii=False)
    assert private not in payload
    captured=capsys.readouterr()
    assert private not in caplog.text+captured.out+captured.err
    assert result['status']=='empty' and result['data']['facts']==[]
    assert result['data']['masked'] is True and result['data']['privacy_review_required'] is True
    assert any('좌표 연결에서 제외' in warning for warning in result['data']['warnings'])
    assert positions==original  # 요청의 원문 토큰이나 좌표를 제자리 수정하지 않는다.


def test_spatial_cross_token_masking_and_normal_money_are_both_preserved():
    # 주민번호가 줄바꿈으로 나뉘고 뒷부분에 '원'이 붙어도 일부를 임금으로 복원하지 않는다.
    text='근로계약서\n900101\n1234567원\n월급\n기본급\n메모\n2,400,000원'
    positions=[{'page':1,'ocr_tokens':[
        _ocr_token(0,'월급',10,80),_ocr_token(1,'900101',200,50),
        _ocr_token(2,'1234567원',200,80),_ocr_token(3,'기본급',10,130),
        _ocr_token(4,'2,400,000원',200,130,130)]}]
    result=m3._result([text],['ocr'],[],source_locations=positions)
    assert [(f['field'],f['value']) for f in result['data']['facts']]==[('base_salary','2400000')]
    payload=json.dumps(result,ensure_ascii=False)
    assert '900101' not in payload and '1234567' not in payload
    assert result['status']=='success' and result['data']['facts'][0]['needs_review'] is True


@pytest.mark.parametrize('amount,value',[('250만원','2500000'),('2,400,000원','2400000'),('10320원','10320')])
def test_spatial_mask_guard_keeps_normal_amounts_and_coordinates(amount,value):
    positions=[{'page':1,'image_size':[500,300], 'ocr_tokens':[
        _ocr_token(0,'기본급',10,80),_ocr_token(1,amount,200,80,140)]}]
    result=m3._result(['근로계약서\n기본급\n메모\n'+amount],['ocr'],[],source_locations=positions)
    assert_contract(result)
    assert result['data']['facts'][0]['value']==value
    assert result['data']['facts'][0]['extraction_method']=='ocr'
    link=result['data']['source_locations'][0]['table_links'][0]
    assert link['value']==value and link['value_token_id']==1
    assert result['data']['source_locations'][0]['ocr_tokens'][1]['box']==positions[0]['ocr_tokens'][1]['box']


def test_spatial_mask_uses_names_from_other_pages_and_handles_reader_failure():
    positions=[{'page':2,'ocr_tokens':[_ocr_token(0,'기본급',10,80),_ocr_token(1,'2400000원',200,80)]}]
    # 기존 이름 마스킹이 '기본급'을 이름으로 판별한 상황에서도 원문 라벨이 재등장하지 않는다.
    result=m3._result(['성명: 기본급','기본급\n2400000원'],['text','ocr'],['2쪽 OCR 일부 실패'],source_locations=positions)
    assert result['status']=='error' and result['data']['facts']==[]
    assert '기본급' not in json.dumps(result,ensure_ascii=False)


def test_spatial_private_candidate_is_removed_without_losing_same_row_salary():
    private='9001011234567'
    positions=[{'page':1,'ocr_tokens':[_ocr_token(0,'월급',10,80),
        _ocr_token(1,private+'원',200,80,180),_ocr_token(2,'250만원',400,80)]}]
    result=m3._result(['근로계약서\n월급\n'+private+'원\n250만원'],['ocr'],[],source_locations=positions)
    assert result['status']=='success'
    assert [(f['field'],f['value']) for f in result['data']['facts']]==[('monthly_salary','2500000')]
    link=result['data']['source_locations'][0]['table_links'][0]
    assert len(link['candidates'])==1 and link['value_token_id']==2
    assert private not in json.dumps(result,ensure_ascii=False)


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


def _patch_pdf_page_failures(monkeypatch, failed_pages, phase, last_page_text='근로계약서\n시급 12000원'):
    """파일 열기 검사는 유지하고 페이지 접근·추출 실패만 재현한다."""
    import pymupdf
    contents = ['근로계약서\n근로자 성명: 홍길동\n월급 2500000원',
                '근로계약서\n근무시간 09:00~18:00', last_page_text]

    class Page:
        def __init__(self, number):
            self.number = number

        def get_text(self, *args, **kwargs):
            if phase == 'extract' and self.number in failed_pages:
                raise ValueError('홍길동 900101-1234567 private_name.pdf')
            return contents[self.number - 1]

        def get_images(self, **kwargs):
            return []

    class Reader:
        needs_pass = False
        page_count = len(contents)

        def load_page(self, index):
            number = index + 1
            if phase == 'access' and number in failed_pages:
                raise ValueError('홍길동 900101-1234567 private_name.pdf')
            return Page(number)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()

        def close(self):
            pass

    monkeypatch.setattr(pymupdf, 'open', lambda *args, **kwargs: Reader())


@pytest.mark.parametrize('failed_pages', [{1}, {2}, {3}, {1, 2, 3}])
@pytest.mark.parametrize('phase', ['access', 'extract'])
def test_pdf_page_failure_preserves_other_facts_and_page_numbers(tmp_path, monkeypatch, caplog, capsys, failed_pages, phase):
    path = tmp_path / 'private_name.pdf'
    blank_pdf(path, 3)
    _patch_pdf_page_failures(monkeypatch, failed_pages, phase)
    ocr_calls = []
    monkeypatch.setattr(m3, '_ocr_page', lambda *args: ocr_calls.append(args))
    result = m3.extract_document_facts('f_partial_pdf', str(path))
    assert_contract(result)
    assert result['status'] == 'error' and result['error']
    assert result['data']['pages'] == 3
    expected = {1: ('monthly_salary', '2500000'), 2: ('work_hours', '09:00~18:00'),
                3: ('hourly_wage', '12000')}
    assert [(f['page'], f['field'], f['value']) for f in result['data']['facts']] == [
        (page, *expected[page]) for page in expected if page not in failed_pages]
    for page in failed_pages:
        assert any(f'{page}쪽 PDF 텍스트 추출 실패' in item for item in result['missing_inputs'])
    assert not ocr_calls  # 실패를 빈 텍스트로 오인해 OCR을 자동 실행하지 않는다.
    assert result['data']['masked'] and result['data']['privacy_review_required']
    assert result['data']['precision_suggestion']['recommended']
    captured = capsys.readouterr()
    payload = json.dumps(result, ensure_ascii=False) + caplog.text + captured.out + captured.err
    assert all(private not in payload for private in ['홍길동', '900101-1234567', 'private_name.pdf'])


def test_pdf_middle_page_failure_keeps_later_ocr_fact_and_coordinates(tmp_path, monkeypatch):
    path = tmp_path / 'mixed.pdf'
    blank_pdf(path, 3)
    _patch_pdf_page_failures(monkeypatch, {2}, 'extract', last_page_text='')
    readers = m3._format_readers()
    text = readers.OCRText('근로계약서\n시급 12000원', [], [100, 200])
    calls = []

    def recognize(path, page):
        calls.append(page)
        return text

    monkeypatch.setattr(m3, '_ocr_page', recognize)
    result = m3.extract_document_facts('f_mixed', str(path))
    assert_contract(result)
    assert result['status'] == 'error' and calls == [3]
    facts = result['data']['facts']
    assert [(f['page'], f['field']) for f in facts] == [(1, 'monthly_salary'), (3, 'hourly_wage')]
    assert facts[1]['extraction_method'] == 'ocr' and facts[1]['needs_review']
    assert result['data']['source_locations'][0]['page'] == 3
    assert result['data']['source_locations'][0]['image_size'] == [100, 200]


def _pdf_with_image_and_text(path, size=(500, 700), fixture_page=None, form=False):
    from io import BytesIO
    from reportlab.pdfgen.canvas import Canvas
    from reportlab.lib.utils import ImageReader
    from pypdf import PdfReader

    buffer = BytesIO()
    canvas = Canvas(buffer, pagesize=(595, 842))
    if form:
        canvas.beginForm('scan')
    with Image.new('RGB', size, 'white') as image:
        canvas.drawImage(ImageReader(image), 0, 0, width=595, height=800)
    if form:
        canvas.endForm()
        canvas.doForm('scan')
    canvas.drawString(20, 820, 'scanned by scanner')
    canvas.save()
    writer = PdfWriter()
    with PdfReader(buffer) as reader:
        writer.add_page(reader.pages[0])
        if fixture_page is not None:
            with PdfReader(str(Path(__file__).parent / 'fixtures/contract.pdf')) as fixture:
                writer.pages[0].merge_page(fixture.pages[fixture_page])
        writer.write(path)


@pytest.mark.parametrize('form', [False, True])
def test_sparse_text_scan_attempts_ocr_without_replacing_existing_facts(tmp_path, monkeypatch, form):
    path = tmp_path / 'sparse_scan.pdf'
    _pdf_with_image_and_text(path, fixture_page=1, form=form)
    calls = []
    monkeypatch.setattr(m3, '_ocr_page', lambda *args: calls.append(args))
    texts, methods, failures = m3._read_pages(path)
    baseline = m3._result([str(texts[0])], methods, failures)
    result = m3.extract_document_facts('f_sparse_scan', str(path))
    assert_contract(result)
    assert len(calls) == 2 and methods == ['text'] and not failures
    assert result['status'] == 'success'
    assert result['data']['facts']
    assert [{k: v for k, v in f.items() if k != 'needs_review'} for f in result['data']['facts']] == [
        {k: v for k, v in f.items() if k != 'needs_review'} for f in baseline['data']['facts']]
    assert all(f['needs_review'] and f['extraction_method'] == 'text' for f in result['data']['facts'])
    location = result['data']['source_locations'][0]
    assert location['page'] == 1 and location['ocr_review']['original_text_preserved']
    assert location['ocr_review']['automatic_execution'] is False
    assert any('1쪽' in item and 'OCR' in item for item in result['missing_inputs'])
    suggestion = result['data']['precision_suggestion']
    assert suggestion['recommended'] and suggestion['target_pages'] == [1]
    assert not suggestion['automatic_execution']
    assert any(r['code'] == 'partial_text_ocr_review' for r in suggestion['reasons'])
    assert 'scanned by scanner' in texts[0]  # 추출 문자열도 그대로 보존한다.


def test_watermark_only_scan_returns_review_even_without_facts(tmp_path, monkeypatch):
    path = tmp_path / 'watermark.pdf'
    _pdf_with_image_and_text(path)
    calls = []
    monkeypatch.setattr(m3, '_ocr_page', lambda *args: calls.append(args) or '')
    result = m3.extract_document_facts('f_watermark', str(path))
    assert_contract(result)
    assert result['status'] == 'empty' and not result['data']['facts']
    assert len(calls) == 1
    assert result['data']['precision_suggestion']['recommended']
    assert result['data']['precision_suggestion']['target_pages'] == [1]
    assert any('OCR' in item for item in result['missing_inputs'])


def test_watermark_scan_ocr_adds_page_fact_and_preserves_native_text(tmp_path, monkeypatch):
    path = tmp_path / 'watermark-with-contract.pdf'
    _pdf_with_image_and_text(path)
    monkeypatch.setattr(m3, '_ocr_page', lambda *args: '근로계약서\n시급 12000원')
    result = m3.extract_document_facts('f_watermark_ocr', str(path))
    assert result['status'] == 'success'
    assert result['data']['facts'][0]['field'] == 'hourly_wage'
    assert result['data']['facts'][0]['needs_review']
    assert result['data']['source_locations'][-1]['ocr_review']['automatic_execution']
    assert 'scanned by scanner' in result['data']['masked_pages'][0]


@pytest.mark.parametrize('size,fixture_page', [((80, 80), 1), ((500, 700), 0)])
def test_small_logo_or_sufficient_native_text_does_not_propose_scan_ocr(tmp_path, monkeypatch, size, fixture_page):
    path = tmp_path / 'normal.pdf'
    _pdf_with_image_and_text(path, size=size, fixture_page=fixture_page)
    monkeypatch.setattr(m3, '_ocr_page', lambda *args: pytest.fail('정상 텍스트 OCR 실행'))
    result = m3.extract_document_facts('f_normal', str(path))
    assert result['status'] == 'success'
    assert not any(loc.get('ocr_review') for loc in result['data']['source_locations'])
    assert not any('OCR 필요 여부' in item for item in result['missing_inputs'])


@pytest.mark.parametrize('text,expected', [('x' * 80, True), ('x' * 81, False),
                                         ('x' * 90 + '\ufffd' * 3, True), ('', False)])
def test_partial_text_scan_quality_thresholds(tmp_path, text, expected):
    from pypdf import PdfReader

    path = tmp_path / 'quality.pdf'
    _pdf_with_image_and_text(path)
    with PdfReader(str(path)) as reader:
        assert bool(m3._pdf_ocr_review(reader.pages[0], text)) == expected


def test_image_resource_check_failure_keeps_text_and_hides_private_exception(caplog):
    class BrokenPage:
        def get(self, *args):
            raise ValueError('홍길동 900101-1234567 private_scan.pdf')

    review = m3._pdf_ocr_review(BrokenPage(), '월급 2500000원')
    result = m3._result(['근로계약서\n월급 2500000원'], ['text'], [],
                        source_locations=[dict(page=1, kind='pdf_page', ocr_review=review)])
    assert_contract(result)
    assert result['status'] == 'success'
    assert result['data']['facts'][0]['value'] == '2500000'
    assert review['reason'] == 'image_resources_unchecked'
    payload = caplog.text + json.dumps(result, ensure_ascii=False)
    assert all(private not in payload for private in ['홍길동', '900101-1234567', 'private_scan.pdf'])


def test_text_pages_do_not_call_ocr(monkeypatch):
    def fail(*args):
        raise AssertionError("텍스트 페이지에 OCR 호출")

    monkeypatch.setattr(m3, "_ocr_page", fail)
    result = m3.extract_document_facts("f_text", str(Path(__file__).parent / "fixtures/contract.pdf"))
    assert result["status"] == "success"


@pytest.mark.parametrize('review,source,sample',[
    ('contract_review','_source','privacy_contract.pdf'),
    ('payslip_review','_payslip_source','privacy_payslip.pdf'),
])
@pytest.mark.parametrize('failure',['missing','hash','json'])
def test_reference_fault_preserves_masked_facts_and_reports_error(monkeypatch,caplog,capsys,review,source,sample,failure):
    path=str(ROOT/'3_analytics/samples'/sample)
    baseline=m3.extract_document_facts('reference_failure',path)
    assert baseline['status']=='success' and baseline['data']['facts']
    private='가상비밀원문'
    def broken():
        if failure=='missing':raise FileNotFoundError(private)
        if failure=='hash':raise ValueError(private)
        raise json.JSONDecodeError(private,private,0)
    monkeypatch.setattr(m3._document_checker(),source,broken)
    result=m3.extract_document_facts('reference_failure',path)
    assert_contract(result)
    assert result['status']=='error' and result['error'] and result['missing_inputs']
    assert result['data']['facts']==baseline['data']['facts']
    assert result['data']['pages']==baseline['data']['pages']
    assert result['data']['source_format']==baseline['data']['source_format']
    assert result['data']['masked'] and result['data']['privacy_review_required']
    assert result['data'][review]['applied'] is False
    assert result['data'][review]['document_status']=='unreadable'
    assert result['data'][review]['items']==[]
    other='payslip_review' if review=='contract_review' else 'contract_review'
    assert result['data'][other]==baseline['data'][other]
    captured=capsys.readouterr()
    assert private not in json.dumps(result,ensure_ascii=False)+caplog.text+captured.out+captured.err


def test_check_module_or_suggestion_fault_does_not_discard_facts(monkeypatch):
    text='근로계약서\n월급 250만원'
    baseline=m3._result([text],['text'],[])
    def broken(*args,**kwargs):raise RuntimeError('가상 원문 예외')
    with monkeypatch.context() as patch:
        patch.setattr(m3._document_checker(),'suggest_precision',broken)
        result=m3._result([text],['text'],[])
        assert result['status']=='error'
        assert result['data']['facts']==baseline['data']['facts']
        assert result['data']['contract_review']==baseline['data']['contract_review']
        assert result['data']['precision_suggestion']=={}
    monkeypatch.setattr(m3,'_document_checker',broken)
    result=m3._result([text],['text'],[])
    assert_contract(result)
    assert result['status']=='error' and result['data']['facts']==baseline['data']['facts']
    assert result['data']['contract_review']['items']==[]
    assert result['data']['payslip_review']['items']==[]


def test_invalid_review_and_combined_reader_error_preserve_partial_data(monkeypatch):
    monkeypatch.setattr(m3._document_checker(),'check_contract',lambda *args:{'unexpected':'가상 원문'})
    failures=['1쪽 OCR 일부 실패']
    result=m3._result(['근로계약서\n월급 250만원'],['ocr'],failures)
    assert result['status']=='error' and result['data']['facts'][0]['value']=='2500000'
    assert result['data']['facts'][0]['needs_review']
    assert failures==['1쪽 OCR 일부 실패'] and failures[0] in result['missing_inputs']
    assert '가상 원문' not in json.dumps(result,ensure_ascii=False)
    result=m3._result([''],['text'],[])
    assert result['status']=='error' and result['data']['facts']==[]


def test_pdf_reading_never_imports_langchain_or_emits_sunset_warning():
    import subprocess
    import sys
    script=("import importlib.util,sys,warnings; warnings.simplefilter('error',DeprecationWarning); "
        f"s=importlib.util.spec_from_file_location('fresh_extract',{str(ROOT/'3_analytics/extract.py')!r}); "
        "m=importlib.util.module_from_spec(s);s.loader.exec_module(m); "
        f"r=m.extract_document_facts('warning_check',{str(ROOT/'3_analytics/tests/fixtures/contract.pdf')!r}); "
        "assert r['status']=='success'; "
        "assert not any(n.startswith('langchain') for n in sys.modules);print('OK')")
    completed=subprocess.run([sys.executable,'-B','-c',script],capture_output=True,text=True,encoding='utf-8',timeout=30)
    assert completed.returncode==0,completed.stderr
    assert completed.stdout.strip()=='OK' and not completed.stderr.strip()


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
