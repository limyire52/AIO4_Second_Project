"""제안·변경 비교·덮어쓰기 방지·프로세스 제한을 검사한다. 모델은 별도 실제 테스트 대상."""
from copy import deepcopy
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from test_extract import ROOT,load,m3,assert_contract,blank_pdf

review=load(ROOT/'3_analytics/document_check.py','test_analysis_review')
precision=load(ROOT/'3_analytics/precision.py','test_precision')
runtime=load(ROOT/'3_analytics/precision.py','test_precision_runtime')


def baseline(text='근로계약서\n월급 2500000원\n근무시간 09:00~18:00'):
    return m3._result([text],['text'],[],'image','image',[{'page':1}],'rapidocr')


def test_missing_item_alone_does_not_suggest_precision():
    result=baseline()
    assert any(i['status']=='missing' for i in result['data']['contract_review']['items'])
    assert not result['data']['precision_suggestion']['recommended']


def test_observable_quality_problems_suggest_but_never_execute():
    result=m3._result(['','근로계약서\n월급 2500000원\n월급 2600000원'],['ocr','text'],[])
    suggestion=result['data']['precision_suggestion']
    assert suggestion['recommended'] and not suggestion['automatic_execution']
    assert suggestion['target_pages']==[1,2]
    assert {'unreadable_content','different_values_for_field'} <= {r['code'] for r in suggestion['reasons']}


def test_docx_complexity_requires_conversion_not_fake_physical_page():
    result=m3._result(['근로계약서\n월급 2500000원'],['text'],[],'docx','docx_block',[
        {'page':1,'kind':'table_row','column_count':4,'merged_cells':True}],'native_docx')
    s=result['data']['precision_suggestion']
    assert s['recommended'] and s['requires_conversion']
    assert s['target_pages']==[] and s['target_blocks']==[1]


def test_default_tool_cannot_be_switched_by_environment(tmp_path,monkeypatch):
    monkeypatch.setenv('M3_OCR_BACKEND','granite')
    def forbidden():raise AssertionError('기본 경로의 모델 로딩')
    monkeypatch.setattr(m3,'_granite_module',forbidden)
    monkeypatch.setattr(m3,'_ocr_module',lambda:SimpleNamespace(recognize_image=lambda p:'근로계약서 월급 2500000원'))
    path=tmp_path/'scan.png'
    with Image.new('RGB',(10,10)) as image:image.save(path)
    assert m3.extract_document_facts('f',str(path))['data']['reader_backend']=='rapidocr'


def test_comparison_preserves_both_results_and_never_selects_new_value():
    a=baseline();b=deepcopy(a)
    b['data']['facts'][0].update(value='2600000',raw_text='월급 2600000원',extraction_method='ocr',needs_review=True)
    original=deepcopy((a,b))
    result=review.compare_results(a,b,[1])
    assert (a,b)==original
    assert result['baseline_preserved'] and not result['automatic_overwrite']
    assert result['counts']['different']==1 and result['counts']['same']==1
    changed=next(r for r in result['rows'] if r['status']=='different')
    assert changed['selected_value'] is None and changed['needs_review']
    assert changed['basic_facts'][0]['value']=='2500000'
    assert changed['precision_facts'][0]['value']=='2600000'


def test_partial_scope_only_and_units_are_not_silently_converted():
    a=baseline();a['data']['facts'].append(dict(a['data']['facts'][0],page=2,value='3000000'))
    b=baseline();b['data']['facts'][0]['unit']='원'
    result=review.compare_results(a,b,[1])
    assert all(r['page']==1 for r in result['rows'])
    assert result['counts']['different']==1


@pytest.mark.parametrize('remove_side,expected',[('basic','only_precision'),('precise','only_basic')])
def test_one_engine_missing_is_not_legal_absence(remove_side,expected):
    a=baseline();b=deepcopy(a)
    (a if remove_side=='basic' else b)['data']['facts'].pop(0)
    result=review.compare_results(a,b,[1])
    assert result['counts'][expected]==1


@pytest.fixture
def configured(tmp_path,monkeypatch):
    model=tmp_path/'model';model.mkdir()
    (model/'config.json').write_text('{}');(model/'model.safetensors').touch()
    monkeypatch.setenv('M3_PRECISION_ENABLED','1')
    monkeypatch.setenv('M3_PRECISION_PYTHON',sys.executable)
    monkeypatch.setenv('M3_GRANITE_MODEL_DIR',str(model))
    monkeypatch.setenv('M3_PRECISION_WORK_DIR',str(tmp_path/'work'))
    path=tmp_path/'contract.png'
    with Image.new('RGB',(20,20)) as image:image.save(path)
    monkeypatch.setattr(precision._module('extract'),'extract_document_facts',lambda *args:baseline())
    return path,precision


def test_disabled_and_docx_keep_basic(configured,monkeypatch):
    path,rt=configured
    monkeypatch.setenv('M3_PRECISION_ENABLED','0')
    result=precision.analyze_document_precisely('f',str(path))
    assert_contract(result)
    assert result['data']['precision_state']=='disabled'
    assert result['data']['basic_result']['data']['facts'][0]['value']=='2500000'
    monkeypatch.setattr(precision._module('extract'),'extract_document_facts',lambda *args:m3._result(['근로계약서 월급 2500000원'],['text'],[],'docx','docx_block',[],'native_docx'))
    assert precision.analyze_document_precisely('f',str(path))['data']['precision_state']=='conversion_required'


def test_worker_success_and_input_validation(configured,monkeypatch):
    path,rt=configured
    precise=baseline();precise['data']['reader_backend']='granite_docling'
    monkeypatch.setattr(rt,'run_worker',lambda *args:precise)
    result=precision.analyze_document_precisely('f',str(path),[1])
    assert_contract(result)
    assert result['status']=='success' and result['data']['comparison']['counts']['same']==2
    assert result['data']['basic_result']==baseline()
    for pages in ([True],[0],[2],[1,1],[1,2,3,4]):
        assert precision.analyze_document_precisely('f',str(path),pages)['status']!='success'
    assert precision.analyze_document_precisely('f',str(path),timeout_seconds=True)['status']=='error'


def test_corrupt_worker_response_and_source_change_keep_basic(configured,monkeypatch):
    path,rt=configured
    monkeypatch.setattr(rt,'run_worker',lambda *args:{'status':'nonsense'})
    result=precision.analyze_document_precisely('f',str(path))
    assert result['status']=='error' and result['data']['basic_result']==baseline()
    def replace(*args):
        path.write_bytes(b'changed source')
        return baseline()
    monkeypatch.setattr(rt,'run_worker',replace)
    result=precision.analyze_document_precisely('f',str(path))
    assert result['data']['precision_state']=='source_changed'
    assert result['data']['basic_result']==baseline()


@pytest.mark.parametrize('partial', [False, True])
def test_source_change_during_basic_preserves_facts_and_skips_precision(configured, monkeypatch, partial):
    path, rt = configured
    basic = baseline()
    if partial:
        basic.update(status='error', error='기본 분석 시간 초과')
        basic['missing_inputs'] = ['미완료 쪽 확인']
    original = deepcopy(basic)

    def analyze(*args):
        path.write_bytes(b'changed during basic')
        return basic

    monkeypatch.setattr(rt._module('extract'), 'extract_document_facts', analyze)
    monkeypatch.setattr(rt, 'run_worker', lambda *args: pytest.fail('변경된 원본의 정밀 분석 실행'))
    monkeypatch.setattr(rt._module('document_check'), 'compare_results', lambda *args: pytest.fail('변경된 원본 비교'))
    result = rt.analyze_document_precisely('f_change', str(path))
    assert_contract(result)
    assert result['status'] == 'error' and result['data']['precision_state'] == 'source_changed'
    assert result['data']['basic_result'] == original == basic
    assert result['data']['precision_result'] is None and result['data']['comparison'] is None
    assert result['data']['automatic_overwrite'] is False and result['missing_inputs']


def test_source_change_between_basic_and_precision_is_detected(configured, monkeypatch):
    path, rt = configured
    original_configuration = rt.configuration

    def changed_configuration():
        config = original_configuration()
        path.write_bytes(b'changed between stages')
        return config

    monkeypatch.setattr(rt, 'configuration', changed_configuration)
    monkeypatch.setattr(rt, 'run_worker', lambda *args: pytest.fail('분석 간 변경 후 worker 실행'))
    result = rt.analyze_document_precisely('f_between', str(path))
    assert result['data']['precision_state'] == 'source_changed'
    assert result['data']['basic_result'] == baseline() and result['data']['comparison'] is None


def test_source_change_at_precision_slot_boundary_prevents_process_start(configured, monkeypatch):
    from contextlib import contextmanager

    path, rt = configured
    original_lock = rt.exclusive_job

    @contextmanager
    def changed_lock(work_dir):
        with original_lock(work_dir):
            path.write_bytes(b'changed before worker launch')
            yield

    monkeypatch.setattr(rt, 'exclusive_job', changed_lock)
    monkeypatch.setattr(rt.subprocess, 'Popen', lambda *args, **kwargs: pytest.fail('변경 후 프로세스 실행'))
    result = rt.analyze_document_precisely('f_slot_change', str(path))
    assert result['data']['precision_state'] == 'source_changed'
    assert result['data']['basic_result'] == baseline() and result['data']['comparison'] is None


@pytest.mark.parametrize('phase', ['basic', 'precision', 'timeout'])
@pytest.mark.parametrize('mutation', ['replace', 'delete'])
def test_source_mutation_or_loss_preserves_basic_even_on_worker_failure(configured, monkeypatch, phase, mutation, caplog):
    path, rt = configured

    def mutate():
        if mutation == 'replace':
            replacement = path.with_suffix('.replacement')
            replacement.write_bytes(b'new source')
            replacement.replace(path)
        else:
            path.unlink()

    def analyze(*args):
        if phase == 'basic':
            mutate()
        return baseline()

    def worker(*args):
        mutate()
        if phase == 'timeout':
            raise TimeoutError('홍길동 private-file.png')
        return baseline()

    monkeypatch.setattr(rt._module('extract'), 'extract_document_facts', analyze)
    monkeypatch.setattr(rt, 'run_worker', worker)
    monkeypatch.setattr(rt._module('document_check'), 'compare_results', lambda *args: pytest.fail('원본 변경 후 비교'))
    result = rt.analyze_document_precisely('f_mutated', str(path))
    assert_contract(result)
    assert result['status'] == 'error'
    assert result['data']['precision_state'] == ('source_changed' if mutation == 'replace' else 'source_unavailable')
    assert result['data']['basic_result'] == baseline()
    assert result['data']['comparison'] is None and result['data']['precision_result'] is None
    assert all(private not in json.dumps(result, ensure_ascii=False) + caplog.text for private in ['홍길동', 'private-file.png'])


def test_hash_read_failure_after_basic_preserves_facts_and_hides_exception(configured, monkeypatch, caplog):
    path, rt = configured
    original_hash = rt._source_hash
    calls = []

    def unavailable(source):
        calls.append(source)
        if len(calls) > 1:
            raise PermissionError('홍길동 private-file.png')
        return original_hash(source)

    monkeypatch.setattr(rt, '_source_hash', unavailable)
    result = rt.analyze_document_precisely('f_unavailable', str(path))
    assert result['data']['precision_state'] == 'source_unavailable'
    assert result['data']['basic_result'] == baseline()
    assert '홍길동' not in json.dumps(result, ensure_ascii=False) + caplog.text


def test_source_change_during_comparison_discards_comparison_preserves_basic(configured, monkeypatch):
    path, rt = configured
    precise = baseline()
    precise['data']['reader_backend'] = 'granite_docling'
    monkeypatch.setattr(rt, 'run_worker', lambda *args: precise)

    def changed_compare(*args):
        path.write_bytes(b'changed before comparison publication')
        return {'rows': []}

    monkeypatch.setattr(rt._module('document_check'), 'compare_results', changed_compare)
    result = rt.analyze_document_precisely('f_publish', str(path))
    assert result['data']['precision_state'] == 'source_changed'
    assert result['data']['basic_result'] == baseline() and result['data']['comparison'] is None


def test_unchanged_source_uses_hash_from_before_basic_for_comparison(configured, monkeypatch):
    path, rt = configured
    fingerprint = rt._source_hash(path)
    precise = baseline()
    precise['data']['reader_backend'] = 'granite_docling'
    hashes = []

    def worker(source, pages, timeout, config):
        hashes.append(config['source_sha256'])
        return precise

    monkeypatch.setattr(rt, 'run_worker', worker)
    result = rt.analyze_document_precisely('f_same', str(path))
    assert_contract(result)
    assert result['status'] == 'success' and result['data']['precision_state'] == 'completed'
    assert result['data']['document_sha256'] == fingerprint and hashes == [fingerprint]
    assert result['data']['basic_result'] == baseline()
    assert result['data']['comparison']['counts']['same'] == 2


def test_worker_with_unmasked_payload_is_not_accepted(configured,monkeypatch):
    path,rt=configured
    bad=baseline();bad['data']['reader_backend']='granite_docling';bad['data']['masked']=False
    monkeypatch.setattr(rt,'run_worker',lambda *args:bad)
    result=precision.analyze_document_precisely('f',str(path))
    assert result['status']=='error'
    assert result['data']['basic_result']==baseline()
    assert result['data']['precision_result'] is None


@pytest.mark.parametrize('failure,state',[(TimeoutError,'timed_out'),(RuntimeError,'failed'),('busy','busy')])
def test_failures_preserve_baseline(configured,monkeypatch,failure,state,caplog):
    path,rt=configured
    def fail(*args):raise (rt.PrecisionBusyError if failure=='busy' else failure)('홍길동 private.png')
    monkeypatch.setattr(rt,'run_worker',fail)
    result=precision.analyze_document_precisely('f',str(path))
    assert result['data']['precision_state']==state
    assert result['data']['basic_result']==baseline()
    assert '홍길동' not in json.dumps(result,ensure_ascii=False)+caplog.text


def test_real_process_timeout_and_lock_release(tmp_path,monkeypatch):
    # 작은 대기 프로세스로 실제 종료·잠금 반환을 확인한다. 모델을 로딩하지 않는다.
    (tmp_path/'precision.py').write_text('import time\ntime.sleep(30)\n',encoding='utf-8')
    monkeypatch.setattr(runtime,'ROOT',tmp_path)
    config=dict(python=Path(sys.executable),model_dir=tmp_path,work_dir=tmp_path/'work')
    with pytest.raises(TimeoutError):runtime.run_worker(tmp_path/'dummy.png',[1],1,config)
    with runtime.exclusive_job(config['work_dir']):
        with pytest.raises(runtime.PrecisionBusyError):
            with runtime.exclusive_job(config['work_dir']):pass
    with runtime.exclusive_job(config['work_dir']):pass


def test_worker_maps_selected_pdf_page_back_to_original(tmp_path,monkeypatch,capsys):
    path=tmp_path/'two.pdf';blank_pdf(path,2)
    extract=precision._module('extract')
    parsed=(['근로계약서 월급 2500000원'],['ocr'],[],'pdf','pdf_page',[{'page':2}],'granite_docling')
    monkeypatch.setitem(sys.modules,'torch',SimpleNamespace(set_num_threads=lambda n:None,set_num_interop_threads=lambda n:None))
    monkeypatch.setattr(extract,'_granite_module',lambda:SimpleNamespace(read_pdf=lambda path,pages:parsed))
    assert precision._worker(path,[2])==0
    result=json.loads(capsys.readouterr().out)
    assert result['data']['pages']==2 and result['data']['facts'][0]['page']==2


def test_work_log_worker_maps_record_and_review_page_to_original(tmp_path,monkeypatch,capsys):
    path = tmp_path / 'work.pdf'
    blank_pdf(path, 2)
    extract = precision._module('extract')
    parsed = (['근무일지\n2026-12-01 출근 22:00 퇴근 익일 06:00 휴게 없음'], ['ocr'], [],
              'pdf', 'pdf_page', [{'page': 2}], 'granite_docling')
    monkeypatch.setitem(sys.modules, 'torch', SimpleNamespace(set_num_threads=lambda n:None,set_num_interop_threads=lambda n:None))
    monkeypatch.setattr(extract, '_granite_module', lambda:SimpleNamespace(read_pdf=lambda path,pages:parsed))
    assert precision._worker(path, [2]) == 0
    result = json.loads(capsys.readouterr().out)
    record = result['data']['work_log']['records'][0]
    assert record['page'] == 2 and record['row_id'].startswith('pdf_page:2:')
    assert any(item.startswith('2쪽 근무일지 행 ') for item in result['missing_inputs'])
    assert not any(item.startswith('1쪽 근무일지 행 ') for item in result['missing_inputs'])


def test_repeated_statement_worker_maps_occurrences_to_real_pdf_page(tmp_path,monkeypatch,capsys):
    path = tmp_path/'repeated.pdf'
    blank_pdf(path, 2)
    extract = precision._module('extract')
    parsed = (['급여명세서\n식대 100000원\n식대 100000원'],['ocr'],[],
              'pdf','pdf_page',[{'page':2}],'granite_docling')
    monkeypatch.setitem(sys.modules,'torch',SimpleNamespace(set_num_threads=lambda n:None,set_num_interop_threads=lambda n:None))
    monkeypatch.setattr(extract,'_granite_module',lambda:SimpleNamespace(read_pdf=lambda path,pages:parsed))
    assert precision._worker(path,[2])==0
    result=json.loads(capsys.readouterr().out)
    detail=result['data']['statement_details']
    assert len(detail['line_items'])==2
    assert all(i['page']==2 and i['occurrence_id'].startswith('text:2:') for i in detail['line_items'])
    assert set(detail['repeat_groups'][0]['occurrence_ids'])=={i['occurrence_id'] for i in detail['line_items']}
