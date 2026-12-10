"""Question-only payroll and local continuation, with no external LLM."""
from importlib import import_module
import json
from pathlib import Path
import sys

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'3_analytics'/'tests'))
from test_roster_office import workbook

dialogue = import_module('3_analytics.roster_conversation')
adapter = import_module('1_agent_backend.api.roster_analysis')
api = import_module('1_agent_backend.api.router')


@pytest.fixture
def setup(tmp_path, monkeypatch):
    monkeypatch.setenv('M1_UPLOAD_DIR', str(tmp_path/'uploads'))
    monkeypatch.setenv('M1_SESSION_DIR', str(tmp_path/'sessions'))
    monkeypatch.setenv('M1_REVIEW_DIR', str(tmp_path/'reviews'))
    monkeypatch.setattr(api.graph, 'run_agent', lambda *a, **k: pytest.fail('LLM path called'))
    monkeypatch.setattr(adapter, '_public_laws', lambda *a: [])
    return TestClient(import_module('dev.app').app)


def fixture_file(path, rate=True):
    workbook(path, [['실제 근무기록'], ['통상시급 12,000원' if rate else '시급 미기재'],
        ['성인, 상시 근로자 5인 이상, 일반 근로시간제'], ['휴일은 일요일만, 공휴일 없음'],
        ['이름', '날짜', '출근', '퇴근', '휴게'],
        ['가상가', '2026-12-14', '09:00', '18:00', '12:00-13:00'],
        ['가상나', '2026-12-14', '09:00', '21:00', '12:00-13:00']])


def start(client, tmp_path, question='가상가의 임금을 계산해줘', rate=True, stream=False):
    path = tmp_path/'test.xlsx'
    fixture_file(path, rate)
    uploaded = client.post('/v1/files', files={'file': ('test.xlsx', path.read_bytes())}).json()
    response = client.post('/v1/analyze'+('/stream' if stream else ''), json=dict(question=question,
        reference_date='2026-12-14', file_ids=[uploaded['file_id']],
        file_access_tokens={uploaded['file_id']: uploaded['access_token']}))
    assert response.status_code == 200
    return json.loads(response.text.splitlines()[-1])['data'] if stream else response.json()


def follow(client, result, answer):
    response = client.post('/v1/analyze/'+result['session_id']+'/continue', json={'answer': answer})
    assert response.status_code == 200
    return response.json()


@pytest.mark.parametrize('stream', [False, True])
def test_auto_read_and_continue_in_existing_workspace(setup, tmp_path, stream):
    result = start(setup, tmp_path, stream=stream)
    assert result['status'] == 'needs_input'
    assert result['payroll']['hourly_wage'] == '12000'
    assert len(result['payroll']['records']) == 1
    assert len(result['matched_issues']) == 3
    assert len(result['missing_inputs']) == 1  # only paid entitlement scope is unknown
    worker = result['payroll']['worker_id']
    result = follow(setup, result, '주휴·유급휴일은 제외')
    assert result['status'] == 'partial' and not result['missing_inputs']
    assert result['payroll']['expected_amount'] == 96000
    assert result['payroll']['worker_id'] == worker
    assert result['matched_issues'][2]['calculations'][0]['expected_amount'] == 96000
    assert result['documents'][0]['facts']
    saved = ''.join(p.read_text(encoding='utf8') for p in (tmp_path/'sessions').glob('*.json'))
    assert all(name not in json.dumps(result, ensure_ascii=False)+saved for name in ['가상가', '가상나'])


def test_missing_name_and_rate_followup(setup, tmp_path):
    result = start(setup, tmp_path, question='근무표 임금 계산', rate=False)
    assert not result['payroll']['records']
    result = follow(setup, result, '가상가')
    assert result['payroll']['records'] and result['payroll']['hourly_wage'] is None
    result = follow(setup, result, '시급 12,000원, 주휴·유급휴일은 제외')
    assert result['payroll']['expected_amount'] == 96000
    assert not result['payroll']['rate_from_document']


def test_ambiguous_answer_withholds_total_and_switch_resets_scope(setup, tmp_path):
    result = start(setup, tmp_path)
    result = follow(setup, result, '잘 모르겠어요')
    assert result['status'] == 'needs_input' and not result['payroll'].get('expected_amount')
    result = follow(setup, result, '주휴는 각 주 8시간씩, 유급휴일은 총 8시간')
    assert result['payroll']['expected_amount'] == 288000
    result = follow(setup, result, '가상나로 계산해줘')
    assert result['missing_inputs'] and not result['payroll'].get('expected_amount')
    result = follow(setup, result, '근무분만')
    assert result['payroll']['expected_amount'] == 150000  # 11h base + 3h x .5 premium


def test_file_mutation_fails_closed(tmp_path):
    path = tmp_path/'test.xlsx'; fixture_file(path)
    first, state = dialogue.calculate(path, '가상가 임금', 'local-token')
    path.write_bytes(path.read_bytes()+b'changed')
    changed, _ = dialogue.calculate(path, '', 'local-token', state, '근무분만')
    assert changed['status'] == 'error' and changed['data'] == {}


def test_conflicting_rate_and_negative_overnight_are_not_guessed(tmp_path):
    path = tmp_path/'test.xlsx'; fixture_file(path)
    workbook(path, [['통상시급 12,000원'], ['통상시급 13,000원'],
        ['이름', '날짜', '출근', '퇴근', '휴게'],
        ['가상가', '2026-12-14', '18:00', '04:00', '00:00-01:00']])
    result, state = dialogue.calculate(path, '가상가 임금', 'local-token')
    assert not result['data']['hourly_wage']
    _, state = dialogue.calculate(path, '', 'local-token', state, '다음날 퇴근이 아니에요')
    assert state['options']['overnight_confirmed'] is False


def test_partial_bad_records_are_reported_alongside_missing_conditions(tmp_path):
    path = tmp_path/'test.xlsx'
    workbook(path, [['이름', '날짜', '출근', '퇴근', '휴게'],
        ['가상가', '2026-12-14', '09:00', '18:00', '12:00-13:00'],
        ['가상가', '2026-12-15', '09:00', '18:00', '알 수 없음']])
    result, _ = dialogue.calculate(path, '가상가 임금', 'local-token')
    assert len(result['data']['records']) == 1
    assert any('읽지 못한 행' in item for item in result['missing_inputs'])
    assert any('통상시급' in item for item in result['missing_inputs'])
    assert not result['data'].get('expected_amount')


def test_law_search_uses_only_public_fixed_terms(monkeypatch):
    calls = []
    tools = import_module('1_agent_backend.agent.tools')
    monkeypatch.setattr(tools, 'get_registered_tools', lambda: {'search_law_articles':
        lambda **kwargs: calls.append(kwargs) or {'sources': []}})
    assert adapter._public_laws('2026-12-14') == []
    assert calls == [dict(issue='근로기준법 제50조 제54조 제55조 제56조',
                          reference_date='2026-12-14', include_cases=False)]


def test_personal_hourly_rate_column_is_selected_locally(tmp_path):
    path = tmp_path/'test.xlsx'
    workbook(path, [['이름', '날짜', '출근', '퇴근', '휴게', '시급(원)'],
        ['가상가', '2026-12-14', '09:00', '18:00', '12:00-13:00', '12000'],
        ['가상나', '2026-12-14', '09:00', '18:00', '12:00-13:00', '14000']])
    result, _ = dialogue.calculate(path, '가상가 임금', 'local-token')
    assert result['data']['hourly_wage'] == '12000'
    result, _ = dialogue.calculate(path, '가상나 임금', 'local-token')
    assert result['data']['hourly_wage'] == '14000'


@pytest.mark.parametrize('name,expected,minutes', [
    ('김하늘', 960000, 4800), ('이도윤', 1086000, 4980), ('박서연', 1080000, 4980),
    ('최민준', 744000, 3420), ('정지우', 1344000, 5880)])
def test_real_converted_roster_question_only(name, expected, minutes):
    path = Path(__file__).resolve().parents[2]/'outputs/01a25d43-roster-test/근무표_변환.xlsx'
    if not path.exists(): pytest.skip('local converted source unavailable')
    result, state = dialogue.calculate(path, name+'의 임금을 계산해줘', 'test-only-token')
    assert result['data']['hourly_wage'] == '12000'
    assert len(result['missing_inputs']) == 1, result['missing_inputs']
    result, state = dialogue.calculate(path, '', 'test-only-token', state, '주휴·유급휴일은 제외')
    assert result['status'] == 'success', result['missing_inputs']
    assert result['data']['expected_amount'] == expected
    assert result['data']['minutes']['work'] == minutes
    assert name not in json.dumps((result, state), ensure_ascii=False)
