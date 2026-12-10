"""Real uploads of non-Excel rosters stay local through follow-up sessions."""
from importlib import import_module
import json
from pathlib import Path
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'3_analytics/tests'))
from test_roster_documents import hwp, hwpx

api=import_module('1_agent_backend.api.router')
adapter=import_module('1_agent_backend.api.roster_analysis')
readers=import_module('3_analytics.roster_readers')


@pytest.fixture
def client(tmp_path,monkeypatch):
    for key,folder in [('M1_UPLOAD_DIR','uploads'),('M1_SESSION_DIR','sessions'),('M1_REVIEW_DIR','reviews')]:
        monkeypatch.setenv(key,str(tmp_path/folder))
    extraction=import_module('3_analytics.extract')
    monkeypatch.setattr(api.tools_mod,'get_registered_tools',lambda:{'extract_document_facts':extraction._extract_with_backend})
    monkeypatch.setattr(api.graph,'run_agent',lambda *a,**k:pytest.fail('Raw roster reached Agent/LLM'))
    monkeypatch.setattr(adapter,'_public_laws',lambda *a:[])
    return TestClient(import_module('dev.app').app)


def analyze(client,path,question):
    upload=client.post('/v1/files',files={'file':('test'+path.suffix,path.read_bytes())})
    assert upload.status_code==200 and upload.json()['status']=='success',upload.text
    data=upload.json();fid=data['file_id']
    response=client.post('/v1/analyze/stream',json=dict(question=question,reference_date='2026-12-10',
        file_ids=[fid],file_access_tokens={fid:data['access_token']}))
    assert response.status_code==200
    return json.loads(response.text.splitlines()[-1])['data']


@pytest.mark.parametrize('suffix',['.hwpx','.hwp'])
def test_hangul_upload_continue_preserves_ui_and_privacy(client,tmp_path,suffix):
    path=tmp_path/('source'+suffix);(hwp if suffix=='.hwp' else hwpx)(path)
    result=analyze(client,path,'가상가의 임금을 계산해줘')
    assert result['status']=='needs_input' and result['payroll']['hourly_wage']=='12000'
    result=client.post('/v1/analyze/'+result['session_id']+'/continue',json={'answer':'주휴·유급휴일은 제외'}).json()
    assert result['payroll']['expected_amount']==96000
    assert len(result['matched_issues'])==3 and result['documents'][0]['source_format']==suffix[1:]
    assert all(f['location_basis']=='office_block' for f in result['documents'][0]['facts'])
    stored=''.join(p.read_text(encoding='utf8') for p in (tmp_path/'sessions').glob('*.json'))
    assert '가상가' not in json.dumps(result,ensure_ascii=False)+stored


def test_real_pdf_upload_has_physical_page_evidence(client,tmp_path):
    path=Path('C:/Users/Playdata/Downloads/근무표.pdf')
    if not path.exists():pytest.skip('local original PDF unavailable')
    result=analyze(client,path,'김하늘 임금 계산')
    assert len(result['payroll']['records'])==14
    assert len(result['missing_inputs'])==1
    result=client.post('/v1/analyze/'+result['session_id']+'/continue',json={
        'answer':'주휴는 각 주 8시간씩, 유급휴일은 총 8시간'}).json()
    assert result['payroll']['expected_amount']==1248000
    assert result['documents'][0]['pages']==2
    assert {f['page'] for f in result['documents'][0]['facts']}=={1,2}
    assert '김하늘' not in json.dumps(result,ensure_ascii=False)


def test_unreadable_roster_never_falls_back_to_llm(client,tmp_path,monkeypatch):
    path=tmp_path/'source.hwpx';hwpx(path)
    monkeypatch.setattr(readers,'read_roster',lambda *a:[])
    result=analyze(client,path,'가상가 임금을 계산해줘')
    assert result['status']=='needs_input'
    assert not result['payroll']['records']
    assert result['session_id']


def test_image_upload_and_ocr_followup(client,tmp_path):
    import pymupdf
    source=Path('C:/Users/Playdata/Downloads/근무표.pdf')
    if not source.exists() or not readers._local_ocr_ready():pytest.skip('local source/models unavailable')
    path=tmp_path/'roster.png'
    with pymupdf.open(source) as doc:
        doc[0].get_pixmap(matrix=pymupdf.Matrix(200/72,200/72),alpha=False).save(path)
    result=analyze(client,path,'김하늘 임금 계산')
    assert result['payroll']['records'] and result['session_id']
    result=client.post('/v1/analyze/'+result['session_id']+'/continue',json={
        'answer':'판독 확인, 주휴·유급휴일은 제외, 휴일 날짜: 2026-12-20'}).json()
    assert result['payroll']['expected_amount']==480000
    assert result['documents'][0]['source_format']=='image'
    assert all(f['extraction_method']=='ocr' for f in result['documents'][0]['facts'])
    assert '김하늘' not in json.dumps(result,ensure_ascii=False)
