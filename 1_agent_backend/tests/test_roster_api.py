"""Real upload/API paths must never invoke the Agent for named spreadsheets."""
from importlib import import_module
from pathlib import Path
import json
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'3_analytics'/'tests'))
from test_roster_office import workbook, settings

api = import_module('1_agent_backend.api.router')
app = import_module('dev.app').app


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv('M1_UPLOAD_DIR', str(tmp_path/'uploads'))
    monkeypatch.setenv('M1_SESSION_DIR', str(tmp_path/'sessions'))
    monkeypatch.setenv('M1_REVIEW_DIR', str(tmp_path/'reviews'))
    extraction = import_module('3_analytics.extract')
    monkeypatch.setattr(api.tools_mod, 'get_registered_tools', lambda: {
        'extract_document_facts': extraction._extract_with_backend})
    monkeypatch.setattr(api.graph, 'run_agent', lambda *a, **k: pytest.fail('외부 Agent 경로에 진입함'))
    return TestClient(app)


def upload(client, tmp_path):
    path = tmp_path/'roster.xlsx'
    workbook(path, [['이름', '날짜', '출근', '퇴근', '휴게'],
                    ['가상가', '2026-12-14', '09:00', '18:00', '12:00-13:00'],
                    ['가상나', '2026-12-14', '09:00', '21:00', '12:00-13:00']])
    response = client.post('/v1/files', files={'file': ('roster.xlsx', path.read_bytes())})
    assert response.status_code == 200 and response.json()['status'] == 'success'
    return response.json()


@pytest.mark.parametrize('stream', [False, True])
def test_named_payroll_never_calls_agent_and_does_not_store_names(client, tmp_path, stream):
    uploaded = upload(client, tmp_path)
    fid = uploaded['file_id']
    payload = dict(question='가상가의 임금을 계산해 주세요', reference_date='2026-12-14',
                   file_ids=[fid], file_access_tokens={fid: uploaded['access_token']}, payroll=settings())
    response = client.post('/v1/analyze'+('/stream' if stream else ''), json=payload)
    assert response.status_code == 200
    result = json.loads(response.text.splitlines()[-1])['data'] if stream else response.json()
    assert result['payroll']['expected_amount'] == 96000
    assert result['payroll']['external_llm_used'] is False
    assert '가상가' not in response.text and '가상나' not in response.text
    cache = tmp_path/'uploads'/f'{fid}.extraction.json'
    assert '가상가' not in cache.read_text(encoding='utf8')
    # 완료 후 후속 질문용 세션은 남기되 대상 이름은 저장하지 않는다.
    sessions = list((tmp_path/'sessions').glob('*.json'))
    assert len(sessions) == 1 and result['session_id']
    assert all('가상가' not in item.read_text(encoding='utf8') and
               '가상나' not in item.read_text(encoding='utf8') for item in sessions)
    denied = client.post('/v1/analyze', json={**payload, 'file_access_tokens': {}})
    assert denied.status_code == 403
    removed = client.delete(f'/v1/files/{fid}', headers={'X-M1-File-Token': uploaded['access_token']})
    assert removed.status_code == 200 and not cache.exists()


def test_spreadsheet_without_settings_stays_local(client, tmp_path):
    uploaded = upload(client, tmp_path)
    result = client.post('/v1/analyze', json=dict(question='가상가', reference_date='2026-12-14',
            file_ids=[uploaded['file_id']], file_access_tokens={uploaded['file_id']: uploaded['access_token']}))
    assert result.status_code == 200 and result.json()['status'] == 'needs_input'
    assert result.json()['payroll']['external_llm_used'] is False


def test_generic_spreadsheet_question_uses_document_analysis(client, tmp_path, monkeypatch):
    uploaded = upload(client, tmp_path)
    calls = []
    monkeypatch.setattr(api.graph, 'run_agent', lambda payload: calls.append(payload) or {
        'status': 'completed', 'answer': '일반 문서 분석 결과'})
    response = client.post('/v1/analyze', json=dict(question='이 문서의 근로조건을 확인해 주세요', reference_date='2026-12-14',
        file_ids=[uploaded['file_id']], file_access_tokens={uploaded['file_id']: uploaded['access_token']}))
    assert response.status_code == 200 and len(calls) == 1
    assert response.json()['payroll'] is None


def test_stale_payroll_does_not_hijack_non_excel_documents(monkeypatch):
    local = import_module('1_agent_backend.api.roster_analysis')
    for suffix in ['pdf', 'docx', 'hwp', 'hwpx']:
        monkeypatch.setattr(local, 'authorized_file', lambda *args: Path('contract.'+suffix))
        assert local.local_roster_response({'question': '계약서 전체 분석', 'file_ids': ['x'], 'payroll': {}}) is None


def test_native_xlsx_preview_and_precision_conversion(client, tmp_path):
    uploaded = upload(client, tmp_path)
    fid, token = uploaded['file_id'], uploaded['access_token']
    response = client.get(f'/v1/files/{fid}/pages/2', headers={'X-M1-File-Token': token})
    assert response.status_code == 200 and response.content.startswith(b'\x89PNG')
    denied = client.get(f'/v1/files/{fid}/pages/2')
    assert denied.status_code == 403


def test_hwpx_upload_uses_same_masking_pipeline(client, tmp_path):
    import zipfile
    path = tmp_path/'contract.hwpx'
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('mimetype', 'application/hwp+zip')
        z.writestr('Contents/section0.xml', '<sec xmlns:hp="urn:hp"><hp:p><hp:run><hp:t>근로계약서 월급 2500000원</hp:t></hp:run></hp:p></sec>')
    response = client.post('/v1/files', files={'file': ('contract.hwpx', path.read_bytes())})
    assert response.json()['status'] == 'success'
    assert response.json()['kind'] == 'contract'


def test_legacy_hwp_upload_uses_real_local_reader(client):
    pytest.importorskip('olefile')
    path = Path(__file__).resolve().parents[2]/'3_analytics'/'reference'/'general_contract_moel_2025.hwp'
    response = client.post('/v1/files', files={'file': ('contract.hwp', path.read_bytes())})
    assert response.status_code == 200 and response.json()['status'] == 'success'
    assert response.json()['masked'] is True
