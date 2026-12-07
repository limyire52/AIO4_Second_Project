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
