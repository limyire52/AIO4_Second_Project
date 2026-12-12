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
    assert result['status'] == 'partial'
    assert result['answer'].startswith('근무표 기준 세전 잠정 근무수당은 ')
    assert result['payroll']['hourly_wage'] == '12000'
    assert len(result['payroll']['records']) == 1
    assert len(result['matched_issues']) == 3
    assert len(result['missing_inputs']) == 1  # only paid entitlement scope is unknown
    worker = result['payroll']['worker_id']
    result = follow(setup, result, '주휴·유급휴일은 제외')
    assert result['status'] == 'partial' and not result['missing_inputs']
    assert result['answer'].startswith('근무표 기준 세전 예상 근무수당은 96,000원입니다.')
    assert result['payroll']['expected_amount'] == 96000
    assert result['payroll']['worker_id'] == worker
    assert result['matched_issues'][2]['calculations'][0]['expected_amount'] == 96000
    assert result['documents'][0]['facts']
    saved = ''.join(p.read_text(encoding='utf8') for p in (tmp_path/'sessions').glob('*.json'))
    assert result['roster_evidence']['person']['id'] and 'display_name' not in result['roster_evidence']['person']
    assert all(name not in saved for name in ['가상가', '가상나'])


def test_generic_roster_request_returns_summary_and_selection(setup, tmp_path):
    path = tmp_path/'test.xlsx'
    fixture_file(path)
    uploaded = setup.post('/v1/files', files={'file': ('test.xlsx', path.read_bytes())}).json()
    result = setup.post('/v1/analyze', json=dict(question='근무표에서 근무수당 계산해줘',
        reference_date='2026-12-14', file_ids=[uploaded['file_id']],
        file_access_tokens={uploaded['file_id']: uploaded['access_token']})).json()
    assert len(result['payroll_summary']) == 2
    assert len(result['choices']) == 2 and not result['missing_inputs']
    assert '이름' not in result['answer']
    selected = setup.post('/v1/analyze/'+result['session_id']+'/continue',
                          json={'answer': result['choices'][0]['label']+'을 선택했습니다.'}).json()
    assert selected['answer'].startswith(result['choices'][0]['label']+' 님의 근무수당을 계산하겠습니다.')
    assert [choice['label'] for choice in selected['choices']] == ['전체근무임금', '연장근무수당']
    scoped = setup.post('/v1/analyze/'+result['session_id']+'/continue',
                        json={'answer': selected['choices'][0]['value']}).json()
    assert scoped['payroll'] is not None, scoped
    assert scoped['payroll']['records']
    assert scoped['payroll']['worker_id'] == result['choices'][0]['value']
    assert scoped['payroll']['requested_scope'] == 'total'
    overtime = setup.post('/v1/analyze/'+result['session_id']+'/continue',
                          json={'answer': '연장'}).json()
    assert overtime['payroll']['requested_scope'] == 'overtime'
    assert overtime['payroll']['requested_amount'] < scoped['payroll']['expected_amount']
    assert '연장근무' in overtime['answer']
    assert overtime['payroll']['expected_amount'] == scoped['payroll']['expected_amount']
    fresh = start(setup, tmp_path, question='근무표에서 근무수당 계산해줘')
    selected = follow(setup, fresh, fresh['choices'][0]['label']+'을 선택했습니다.')
    direct_overtime = follow(setup, selected, '연장')
    assert direct_overtime['payroll']['requested_scope'] == 'overtime'
    assert direct_overtime['payroll']['requested_amount'] == overtime['payroll']['requested_amount']


def test_roster_evidence_uses_named_days_and_calculator_buckets():
    path = Path(__file__).resolve().parents[2]/'outputs/01a25d43-roster-test/근무표_변환.xlsx'
    if not path.exists(): pytest.skip('converted roster source unavailable')
    sheets = import_module('3_analytics.roster_readers').read_roster(path)
    def evidence(name):
        response, state = dialogue.calculate(path, name+' 근무수당', 'evidence-token', sheets=sheets)
        return adapter._roster_evidence(sheets, response['data'], state, [], 'file-id', 'evidence-token')
    sky = evidence('김하늘')
    days = {day['date']: day for week in sky['weeks'] for day in week['days']}
    assert days['2026-12-25']['holiday_name'] == '성탄절'
    assert days['2026-12-25']['status'] == '휴무' and days['2026-12-25']['source']['page']
    assert days['2026-12-26']['day_type'] == '무급휴무일'
    assert days['2026-12-26']['buckets']['regular'] == 480
    assert next(item for item in sky['pay_items'] if item['key'] == 'holiday')['zero_reason']
    jiwoo = evidence('정지우')
    days = {day['date']: day for week in jiwoo['weeks'] for day in week['days']}
    assert days['2026-12-20']['buckets']['holiday_within8'] == 480
    assert days['2026-12-20']['buckets']['holiday_over8'] == 120
    assert '8시간 × 12000원 × 50%' in next(item for item in jiwoo['pay_items'] if item['key'] == 'holiday')['formula_text']
    assert any('1일 기준 초과 16시간' in week['weekly_rule_note'] for week in jiwoo['weeks'] if week['weekly_rule_note'])
    minjun = evidence('최민준')
    days = {day['date']: day for week in minjun['weeks'] for day in week['days']}
    assert days['2026-12-21']['crosses_midnight'] and days['2026-12-21']['buckets']['night'] == 300


def test_schedule_consultation_requires_only_name_then_calculates(setup):
    source = Path(__file__).resolve().parents[2]/'outputs/01a25d43-roster-test/근무표_변환.xlsx'
    if not source.exists(): pytest.skip('converted roster source unavailable')
    uploaded = setup.post('/v1/files', files={'file': ('근무표.xlsx', source.read_bytes())}).json()
    request = dict(question='확인해줘', reference_date='2026-12-14', file_ids=[uploaded['file_id']],
                   file_access_tokens={uploaded['file_id']: uploaded['access_token']})
    first = setup.post('/v1/analyze', json=request).json()
    assert first['status'] == 'needs_input'
    assert len(first['followup']['options']) == 5 and len(first['missing_inputs']) == 1
    second = follow(setup, first, '정지우')
    assert second['status'] == 'partial' and '원' in second['headline']
    assert second['law_lookup_status'] == 'unavailable'
    assert len(second['summary']) <= 5 and len(second['cautions']) <= 2
    assert '제50조' not in second['answer'] and second['roster_evidence']['person']['id']
    third = follow(setup, second, '명세서 비교')
    assert third['status'] == 'needs_input'
    assert '급여명세서' in third['answer'] and '첨부' in third['answer']
    assert third['missing_inputs'] and not third['headline']
    formula = follow(setup, third, '계산식 보기')
    assert formula['status'] == 'partial' and '계산 근거' in formula['answer']
    assert formula['law_lookup_status'] == 'unavailable'
    assert '휴일 가산분' in formula['answer'] and '×' in formula['answer']
    assert formula['answer'] != second['answer']
    direct = setup.post('/v1/analyze', json={**request, 'question': '나는 정지우인데 내거에 대해서 확인해줘'}).json()
    assert direct['status'] == 'partial' and direct['payroll']['expected_amount'] == second['payroll']['expected_amount']


@pytest.mark.parametrize('name,extra_choices', [
    ('이도윤', ['유급시간 알려주기', '현재 가정 유지']),
    ('정지우', []),
])
def test_schedule_followup_keeps_details_when_paid_hours_unknown(setup, name, extra_choices):
    source = Path(__file__).resolve().parents[2]/'outputs/01a25d43-roster-test/근무표_변환.xlsx'
    if not source.exists(): pytest.skip('converted roster source unavailable')
    uploaded = setup.post('/v1/files', files={'file': ('근무표.xlsx', source.read_bytes())}).json()
    first = setup.post('/v1/analyze', json={
        'question': '확인해줘', 'reference_date': '2026-12-14',
        'file_ids': [uploaded['file_id']],
        'file_access_tokens': {uploaded['file_id']: uploaded['access_token']}}).json()
    result = follow(setup, first, name)
    choices = [choice['label'] for choice in result['choices']]
    assert choices == extra_choices + ['명세서 비교', '계산식 보기']
    formula = follow(setup, result, '계산식 보기')
    assert '계산 근거' in formula['answer']
    assert [choice['label'] for choice in formula['choices']] == choices
    payslip = follow(setup, formula, '명세서 비교')
    assert payslip['status'] == 'needs_input' and '급여명세서' in payslip['answer']


def test_schedule_paid_hours_buttons_advance_instead_of_repeating(setup):
    source = Path(__file__).resolve().parents[2]/'outputs/01a25d43-roster-test/근무표_변환.xlsx'
    uploaded = setup.post('/v1/files', files={'file': ('근무표.xlsx', source.read_bytes())}).json()
    request = {'question': '확인해줘', 'reference_date': '2026-12-14',
               'file_ids': [uploaded['file_id']],
               'file_access_tokens': {uploaded['file_id']: uploaded['access_token']}}
    first = setup.post('/v1/analyze', json=request).json()
    selected = follow(setup, first, '이도윤')
    assert selected['payroll']['expected_amount'] == 1278000
    ask = follow(setup, selected, '유급시간 알려주기')
    assert ask['status'] == 'needs_input'
    assert '유급휴일 유급시간' in ask['answer'] and ask['answer'] != selected['answer']
    assert '유급휴일 자체 임금' in ask['missing_inputs'][0]
    entered = follow(setup, ask, '8시간')
    assert entered['payroll']['expected_amount'] == 1374000
    assert '8시간 × 통상시급 12,000원 = 96,000원' in entered['headline']
    assert '1,374,000원' in entered['headline']
    assert [choice['label'] for choice in entered['choices']] == ['명세서 비교', '계산식 보기']
    kept_after_entry = follow(setup, entered, '현재 가정 유지')
    assert kept_after_entry['payroll']['expected_amount'] == entered['payroll']['expected_amount']
    assert '앞서 입력한 유급휴일 유급시간 8시간' in kept_after_entry['headline']
    assert '유급휴일분 96,000원' in kept_after_entry['headline']
    assert kept_after_entry['headline'] != entered['headline']
    fresh = setup.post('/v1/analyze', json=request).json()
    fresh_selected = follow(setup, fresh, '이도윤')
    maintained = follow(setup, fresh_selected, '현재 가정 유지')
    assert maintained['payroll']['expected_amount'] == fresh_selected['payroll']['expected_amount']
    assert '현재 가정을 유지합니다' in maintained['answer']
    assert [choice['label'] for choice in maintained['choices']] == ['명세서 비교', '계산식 보기']


@pytest.mark.parametrize('name_answer', [
    '가상가', '나는 가상가야, 내꺼 확인해줘', '난 가상가야, 내꺼 확인해줘'])
def test_self_roster_request_asks_name_then_returns_full_summary(setup, tmp_path, name_answer):
    first = start(setup, tmp_path, question='내꺼 확인해줘')
    assert first['status'] == 'needs_input'
    assert any('누구' in item or '이름' in item for item in first['missing_inputs'])
    result = follow(setup, first, name_answer)
    assert result['status'] == 'partial', result
    assert result['payroll']['records']
    assert result['roster_evidence']['person']['id']
    assert '가상가' in result['headline']


def test_schedule_consultation_missing_rate_asks_only_rate(setup, tmp_path):
    result = start(setup, tmp_path, question='나는 가상가인데 내 근무수당 확인해줘', rate=False)
    assert result['status'] == 'needs_input'
    assert '시급' in result['followup']['question'] and len(result['missing_inputs']) == 1


def test_schedule_switch_to_worker_with_unreadable_times_never_uses_previous_name(setup, tmp_path):
    path = tmp_path/'mixed.xlsx'
    workbook(path, [['근무표'], ['통상시급 12,000원'],
        ['이름', '날짜', '출근', '퇴근', '휴게'],
        ['정지우', '2026-12-14', '09:00', '18:00', '12:00-13:00'],
        ['박서연', '2026-12-14', '', '', '']])
    uploaded = setup.post('/v1/files', files={'file': ('mixed.xlsx', path.read_bytes())}).json()
    first = setup.post('/v1/analyze', json=dict(question='나는 정지우인데 내거 확인해줘',
        reference_date='2026-12-14', file_ids=[uploaded['file_id']],
        file_access_tokens={uploaded['file_id']: uploaded['access_token']})).json()
    switched = follow(setup, first, '박서연')
    assert switched['status'] == 'needs_input'
    assert '박서연 님' in switched['answer']
    assert '정지우 님' not in switched['answer']
    assert switched['payroll'].get('requested_amount') is None


def test_schedule_summary_weekly_followup_does_not_reuse_total_or_assumed_hours(setup):
    source = Path(__file__).resolve().parents[2]/'outputs/01a25d43-roster-test/근무표_변환.xlsx'
    if not source.exists(): pytest.skip('converted roster source unavailable')
    uploaded = setup.post('/v1/files', files={'file': ('근무표.xlsx', source.read_bytes())}).json()
    first = setup.post('/v1/analyze', json=dict(question='확인해줘', reference_date='2026-12-14',
        file_ids=[uploaded['file_id']],
        file_access_tokens={uploaded['file_id']: uploaded['access_token']})).json()
    total = follow(setup, first, '정지우')
    assert total['payroll']['requested_scope'] == 'total'
    weekly = follow(setup, total, '주휴수당은')
    assert weekly['status'] == 'needs_input'
    assert weekly['payroll']['requested_scope'] == 'weekly_holiday'
    assert weekly['payroll'].get('requested_amount') is None
    assert '주휴 유급시간' in weekly['answer']
    calculated = follow(setup, weekly, '주휴는 각 주 8시간씩')
    assert calculated['payroll']['requested_amount'] == 192000


def test_schedule_summary_weekly_check_question_does_not_repeat_total(setup):
    source = Path(__file__).resolve().parents[2]/'outputs/01a25d43-roster-test/근무표_변환.xlsx'
    if not source.exists(): pytest.skip('converted roster source unavailable')
    uploaded = setup.post('/v1/files', files={'file': ('근무표.xlsx', source.read_bytes())}).json()
    first = setup.post('/v1/analyze', json=dict(question='확인해줘', reference_date='2026-12-14',
        file_ids=[uploaded['file_id']],
        file_access_tokens={uploaded['file_id']: uploaded['access_token']})).json()
    total = follow(setup, first, '정지우')
    weekly = setup.post('/v1/analyze/'+total['session_id']+'/continue',
                        json={'answer': '주휴수당 확인해줘', 'mode': 'question'}).json()
    assert weekly['payroll']['requested_scope'] == 'weekly_holiday'
    assert weekly['payroll'].get('requested_amount') is None
    assert '주휴 유급시간' in weekly['answer']
    assert '근무표 기준 세전 예상 근무수당' not in weekly['answer']


@pytest.mark.parametrize('question', ['나 가상가 이거 보고 내거 정리해줘',
                                     '나 가상가인데 이거 보고 내거 정리 해줘',
                                     '난 가상가인데, 내꺼 확인해줘'])
def test_self_named_roster_summary_without_schedule_keyword(setup, tmp_path, question):
    result = start(setup, tmp_path, question=question)
    assert result['status'] == 'partial'
    assert '가상가 님' in result['headline']
    assert result['payroll']['records']
    assert result['roster_evidence']['person']['id']


def test_ambiguous_allowance_defaults_to_total_without_scope_question(setup, tmp_path):
    result = start(setup, tmp_path, question='근무표에서 근무수당 계산해줘')
    assert result['choices'] and result['payroll_summary']
    assert not any('전체 근무임금' in item or '연장근무 임금 중' in item
                   for item in result['missing_inputs'])


def test_completed_roster_session_switches_worker_from_short_question(setup, tmp_path):
    result = start(setup, tmp_path)
    result = follow(setup, result, '주휴·유급휴일은 제외')
    assert result['payroll']['expected_amount'] == 96000 and not result['missing_inputs']
    previous_worker = result['payroll']['worker_id']
    response = setup.post('/v1/analyze/'+result['session_id']+'/continue',
                          json={'answer': '가상나는?', 'mode': 'question'})
    assert response.status_code == 200
    changed = response.json()
    assert changed['session_id'] == result['session_id']
    assert changed['payroll']['worker_id'] != previous_worker
    assert changed['payroll']['records'] and changed['missing_inputs']
    assert changed['answer'].startswith('선택한 분의 근무기록으로 계산을 이어갑니다.')
    assert '가상나' not in json.dumps(changed, ensure_ascii=False)


@pytest.mark.parametrize('question', ['김하늘', '김하늘은', '김하늘은?', '김하늘의 근무수당은?',
                                     '나 김하늘 이거보고 내꺼 확인해줘',
                                     '나 김하늘인데, 내꺼 확인해줘',
                                     '난 김하늘이야, 내꺼 확인해줘',
                                     '나는 김하늘인데 이거 보고 내거 확인해줘'])
def test_missing_worker_does_not_reuse_previous_payroll(setup, tmp_path, question):
    first = start(setup, tmp_path, question='가상가 임금 계산해줘')
    missing = follow(setup, first, question)
    assert missing['status'] == 'needs_input'
    assert '김하늘 님의 근무기록을 찾지 못했습니다' in missing['answer']
    assert '근무표를 추가' in missing['missing_inputs'][0]
    assert missing['payroll'] is None and missing['roster_evidence'] is None
    if question == '김하늘':
        repeated = follow(setup, missing, '김하늘')
        assert '김하늘 님의 근무기록을 찾지 못했습니다' in repeated['answer']
        assert repeated['payroll'] is None
        missing = repeated
    selected = follow(setup, missing, '가상나 임금 계산해줘')
    assert selected['payroll']['records']
    assert selected['payroll']['worker_id'] != first['payroll']['worker_id']


@pytest.mark.parametrize('name_question', ['김하늘', '김하늘은', '나 김하늘인데, 내꺼 확인해줘'])
def test_missing_worker_in_schedule_summary_preserves_followup(setup, tmp_path, name_question):
    first = start(setup, tmp_path, question='나 가상가인데 이거 보고 내거 정리 해줘')
    missing = follow(setup, first, name_question)
    assert missing['status'] == 'needs_input' and missing['payroll'] is None
    assert '김하늘 님의 근무기록을 찾지 못했습니다' in missing['answer']
    resumed = follow(setup, missing, '가상나의 근무수당 확인해줘')
    assert resumed['status'] == 'partial' and resumed['payroll']['records']
    assert resumed['payroll']['worker_id'] != first['payroll']['worker_id']


@pytest.mark.parametrize('question,name', [
    ('난 김하늘이야, 내꺼 확인해줘', '김하늘'),
    ('나는 김하늘이야, 내꺼 확인해줘', '김하늘'),
    ('난 박서연이야, 내꺼 확인해줘', '박서연'),
    ('나는 이도윤이야, 내꺼 확인해줘', '이도윤')])
def test_missing_self_introduced_worker_ignores_previous_worker(setup, tmp_path, question, name):
    first = start(setup, tmp_path, question='가상가 임금 계산해줘')
    missing = follow(setup, first, question)
    assert missing['status'] == 'needs_input'
    assert f'{name} 님의 근무기록을 찾지 못했습니다' in missing['answer']
    assert missing['payroll'] is None


@pytest.mark.parametrize('question', [
    '난 가상나인데, 내꺼 확인해줘', '나는 가상나인데, 내꺼 확인해줘'])
def test_self_introduced_existing_worker_switches_from_previous(setup, tmp_path, question):
    first = start(setup, tmp_path, question='가상가 임금 계산해줘')
    switched = follow(setup, first, question)
    assert switched['payroll']['worker_id'] != first['payroll']['worker_id']
    assert switched['payroll']['records']


@pytest.mark.parametrize('name_question,missing_name', [
    ('박서연', '박서연'), ('박서연은', '박서연'), ('박서연은?', '박서연'),
    ('박서연은요', '박서연'), ('박서연은요?', '박서연'),
    ('김하늘?', '김하늘'), ('김하늘은요?', '김하늘'),
    ('이도윤?', '이도윤'), ('이도윤은?', '이도윤')])
def test_repeated_missing_worker_forms_never_restore_previous_worker(setup, tmp_path, name_question, missing_name):
    path = tmp_path/'single.xlsx'
    workbook(path, [['근무표'], ['통상시급 12,000원'],
        ['이름', '날짜', '출근', '퇴근', '휴게'],
        ['정지우', '2026-12-14', '09:00', '18:00', '12:00-13:00']])
    uploaded = setup.post('/v1/files', files={'file': ('single.xlsx', path.read_bytes())}).json()
    first = setup.post('/v1/analyze', json=dict(question='나는 정지우인데 내거 확인해줘',
        reference_date='2026-12-14', file_ids=[uploaded['file_id']],
        file_access_tokens={uploaded['file_id']: uploaded['access_token']})).json()
    for _ in range(2):
        first = follow(setup, first, name_question)
        assert first['status'] == 'needs_input'
        assert f'{missing_name} 님의 근무기록을 찾지 못했습니다' in first['answer']
        assert first['payroll'] is None


def test_missing_worker_polite_then_bare_stays_missing(setup, tmp_path):
    path = tmp_path/'single.xlsx'
    workbook(path, [['근무표'], ['통상시급 12,000원'],
        ['이름', '날짜', '출근', '퇴근', '휴게'],
        ['정지우', '2026-12-14', '09:00', '18:00', '12:00-13:00']])
    uploaded = setup.post('/v1/files', files={'file': ('single.xlsx', path.read_bytes())}).json()
    first = setup.post('/v1/analyze', json=dict(question='나는 정지우인데 내거 확인해줘',
        reference_date='2026-12-14', file_ids=[uploaded['file_id']],
        file_access_tokens={uploaded['file_id']: uploaded['access_token']})).json()
    for answer in ('박서연은요', '박서연은요?', '박서연'):
        first = follow(setup, first, answer)
        assert '박서연 님의 근무기록을 찾지 못했습니다' in first['answer']
        assert first['payroll'] is None


def test_self_named_existing_worker_switches_in_schedule_summary(setup, tmp_path):
    first = start(setup, tmp_path, question='나 가상가인데 이거 보고 내거 정리 해줘')
    switched = follow(setup, first, '나 가상나 이거보고 내꺼 확인해줘')
    assert switched['status'] == 'partial' and switched['payroll']['records']
    assert switched['payroll']['worker_id'] != first['payroll']['worker_id']


def test_named_person_result_depends_on_uploaded_roster(setup, tmp_path):
    question = '나 박서연 이거보고 내꺼 확인해줘'
    for name, found in [('정지우', False), ('박서연', True)]:
        path = tmp_path / f'{name}.xlsx'
        workbook(path, [['근무표'], ['통상시급 12,000원'],
                        ['이름', '날짜', '출근', '퇴근', '휴게'],
                        [name, '2026-12-14', '09:00', '18:00', '12:00-13:00']])
        uploaded = setup.post('/v1/files', files={'file': (path.name, path.read_bytes())}).json()
        result = setup.post('/v1/analyze', json={
            'question': question, 'reference_date': '2026-12-14',
            'file_ids': [uploaded['file_id']],
            'file_access_tokens': {uploaded['file_id']: uploaded['access_token']}}).json()
        if found:
            assert result['status'] == 'partial' and result['payroll']['records']
            assert '박서연 님' in result['headline']
        else:
            assert result['status'] == 'needs_input' and result['payroll'] is None
            assert '박서연 님의 근무기록을 찾지 못했습니다' in result['answer']


def test_total_and_overtime_questions_show_different_amounts_in_same_session(setup, tmp_path):
    result = start(setup, tmp_path, question='가상가의 근무수당 계산해줘')
    assert result['status'] == 'needs_input'
    assert result['missing_inputs'] == [
        '전체 근무임금과 연장근무 임금 중 무엇을 뜻하나요? “전체” 또는 “연장”으로 답해 주세요.']
    assert 'expected_amount' not in result['payroll']
    result = follow(setup, result, '전체')
    assert not any('전체 근무임금과' in item for item in result['missing_inputs'])
    result = follow(setup, result, '모르겠어. 기본 기준으로 알려줘')
    assert result['payroll']['expected_amount'] == 96000
    assert result['payroll']['requested_amount'] == 96000
    assert result['matched_issues'][2]['calculations'][0]['mode'] == 'total'

    result = setup.post('/v1/analyze/'+result['session_id']+'/continue',
                        json={'answer': '연장근무수당은 얼마야?', 'mode': 'question'}).json()
    assert result['payroll']['minutes']['overtime'] == 0
    assert result['payroll']['expected_amount'] == 96000  # full payroll is retained separately
    assert result['payroll']['requested_amount'] == 0
    assert '연장근무 0시간 0분' in result['answer'] and '0원' in result['answer']
    calc = result['matched_issues'][2]['calculations'][0]
    assert calc['mode'] == 'overtime' and calc['expected_amount'] == 0
    assert [row[0] for row in calc['rows']] == ['overtime_base', 'overtime_premium']

    result = setup.post('/v1/analyze/'+result['session_id']+'/continue',
                        json={'answer': '근무수당 전체는?', 'mode': 'question'}).json()
    assert result['payroll']['requested_amount'] == 96000
    assert result['matched_issues'][2]['calculations'][0]['mode'] == 'total'


def test_weekly_holiday_question_asks_hours_then_returns_only_weekly_pay(setup, tmp_path, monkeypatch):
    monkeypatch.setattr(adapter, '_public_laws', lambda _: [
        dict(law='근로기준법', article=article, verified='verified', url='https://www.law.go.kr',
             summary='시험용 조문', effective_date='2026-12-14')
        for article in ('제55조 제1항', '제55조 제2항', '제56조 제1항')])
    result = start(setup, tmp_path, question='가상가의 주휴수당 계산해줘')
    assert result['status'] == 'needs_input'
    assert result['payroll']['requested_scope'] == 'weekly_holiday'
    assert result['law_lookup_status'] == 'verified'
    assert {ref['article'] for issue in result['matched_issues'] for ref in issue['law_refs']} == {'제55조 제1항'}
    assert 'requested_amount' not in result['payroll']
    assert '96,000원' not in result['answer']
    assert any('주휴 유급시간' in item for item in result['missing_inputs'])
    result = follow(setup, result, '포함해줘')
    assert result['status'] == 'needs_input'
    assert 'requested_amount' not in result['payroll']
    result = follow(setup, result, '8시간')
    assert result['payroll']['requested_amount'] == 96000
    assert result['payroll']['requested_scope'] == 'weekly_holiday'
    assert result['matched_issues'][2]['calculations'][0]['mode'] == 'weekly_holiday'
    assert '주휴분은 96,000원' in result['answer']
    assert {ref['article'] for issue in result['matched_issues'] for ref in issue['law_refs']} == {'제55조 제1항'}


@pytest.mark.parametrize('query_text', ['근무표를 읽고 주휴수당 계산해줘', '근무표를 확인하고 주휴수당 계산해줘'])
def test_roster_read_request_without_name_asks_worker_again(setup, tmp_path, query_text):
    fresh = start(setup, tmp_path, question=query_text)
    assert fresh['status'] == 'needs_input'
    assert any('이름' in item for item in fresh['missing_inputs'])

    selected = start(setup, tmp_path, question='가상가의 주휴수당 계산해줘')
    result = follow(setup, selected, query_text)
    assert result['status'] == 'needs_input'
    assert result['payroll']['records'] == []
    assert any('이름' in item for item in result['missing_inputs'])
    assert '주휴 유급시간' not in result['answer']
    result = follow(setup, result, '가상나')
    assert result['payroll'].get('requested_amount') is None
    assert result['payroll']['requested_scope'] == 'weekly_holiday'
    assert any('주휴 유급시간' in item for item in result['missing_inputs'])


def test_weekly_question_after_excluded_total_asks_for_hours(setup, tmp_path):
    result = start(setup, tmp_path)
    result = follow(setup, result, '주휴·유급휴일은 제외')
    result = setup.post('/v1/analyze/'+result['session_id']+'/continue',
                        json={'answer': '주휴수당 계산해줘', 'mode': 'question'}).json()
    assert result['payroll']['requested_scope'] == 'weekly_holiday'
    assert 'requested_amount' not in result['payroll']
    assert any('주휴 유급시간' in item for item in result['missing_inputs'])


def test_weekly_question_after_overtime_result_switches_to_weekly_scope(setup, tmp_path):
    result = start(setup, tmp_path, question='가상가의 연장수당 계산해줘')
    assert result['payroll']['requested_scope'] == 'overtime'
    result = follow(setup, result, '주휴수당 확인해줘')
    assert result['payroll']['requested_scope'] == 'weekly_holiday'
    assert result['payroll'].get('requested_amount') is None
    assert any('주휴 유급시간' in item for item in result['missing_inputs'])
    assert '연장근무' not in result['answer']


def test_bare_weekly_hours_after_overtime_followup_returns_only_weekly_pay(setup, tmp_path):
    result = start(setup, tmp_path, question='가상가의 연장수당 계산해줘')
    result = follow(setup, result, '주휴수당 확인해줘')
    assert result['payroll']['requested_scope'] == 'weekly_holiday'
    assert result['payroll'].get('requested_amount') is None
    result = follow(setup, result, '8')
    assert result['payroll']['requested_scope'] == 'weekly_holiday'
    assert result['payroll']['requested_amount'] == 96000
    assert result['matched_issues'][2]['calculations'][0]['mode'] == 'weekly_holiday'
    assert '연장근무' not in result['answer']


def test_weekly_choice_resolves_broad_allowance_scope(setup, tmp_path):
    result = start(setup, tmp_path, question='가상가의 근무수당 계산해줘')
    result = follow(setup, result, '주휴수당')
    assert result['payroll']['requested_scope'] == 'weekly_holiday'
    assert 'requested_amount' not in result['payroll']
    assert not any('전체 근무임금과' in item for item in result['missing_inputs'])


def test_completed_weekly_pay_switches_to_bare_overtime_question(setup, tmp_path):
    result = start(setup, tmp_path, question='가상가의 주휴수당 계산해줘')
    weekly = follow(setup, result, '8시간')
    assert weekly['payroll']['requested_scope'] == 'weekly_holiday'
    overtime = follow(setup, weekly, '연장수당')
    assert overtime['payroll']['requested_scope'] == 'overtime'
    assert overtime['session_id'] == weekly['session_id']
    assert '주휴분은' not in overtime['answer']


def test_total_request_during_weekly_followup_switches_scope(setup, tmp_path):
    result = start(setup, tmp_path, question='가상가의 주휴수당 계산해줘')
    assert result['status'] == 'needs_input'
    result = follow(setup, result, '전체근무임금 계산해줘')
    assert result['payroll']['requested_scope'] == 'total'
    assert result['payroll']['requested_amount'] == 96000
    assert result['matched_issues'][2]['calculations'][0]['mode'] == 'total'
    assert '주휴 유급시간은 아직 확인되지' not in result['answer']


def test_converted_roster_weekly_request_does_not_show_full_pay(setup):
    path = Path(__file__).resolve().parents[2]/'outputs/01a25d43-roster-test/근무표_변환.xlsx'
    if not path.exists(): pytest.skip('local converted source unavailable')
    uploaded = setup.post('/v1/files', files={'file': ('roster.xlsx', path.read_bytes())}).json()
    result = setup.post('/v1/analyze', json=dict(question='박서연의 주휴수당 계산해줘',
        reference_date='2026-12-14', file_ids=[uploaded['file_id']],
        file_access_tokens={uploaded['file_id']: uploaded['access_token']})).json()
    assert result['payroll']['requested_scope'] == 'weekly_holiday'
    assert '1,080,000원' not in result['answer']
    result = follow(setup, result, '포함해줘')
    assert result['status'] == 'needs_input'
    assert result['payroll']['provisional_weekly_hours']
    assert '추정한 주휴수당' in result['answer']
    assert '1,080,000원' not in result['answer']
    result = follow(setup, result, '8시간')
    assert result['payroll']['requested_amount'] == 192000
    assert result['matched_issues'][2]['calculations'][0]['expected_amount'] == 192000
    assert '192,000원' in result['answer']


def test_converted_roster_switches_from_overtime_to_weekly_on_short_hour_answer(setup):
    path = Path(__file__).resolve().parents[2]/'outputs/01a25d43-roster-test/근무표_변환.xlsx'
    if not path.exists(): pytest.skip('local converted source unavailable')
    uploaded = setup.post('/v1/files', files={'file': ('roster.xlsx', path.read_bytes())}).json()
    request = dict(question='정지우의 연장수당 확인해줘', reference_date='2026-12-14',
        file_ids=[uploaded['file_id']], file_access_tokens={uploaded['file_id']: uploaded['access_token']})
    result = setup.post('/v1/analyze', json=request).json()
    assert result['payroll']['requested_scope'] == 'overtime'
    result = follow(setup, result, '주휴수당 확인해줘')
    assert result['payroll']['requested_scope'] == 'weekly_holiday'
    assert result['payroll'].get('requested_amount') is None
    result = follow(setup, result, '8')
    assert result['payroll']['requested_scope'] == 'weekly_holiday'
    assert result['payroll']['requested_amount'] == 192000
    assert '연장근무' not in result['answer']


def test_weekly_estimate_excludes_sunday_work_from_paid_hours(setup):
    path = Path(__file__).resolve().parents[2]/'outputs/01a25d43-roster-test/근무표_변환.xlsx'
    if not path.exists(): pytest.skip('local converted source unavailable')
    uploaded = setup.post('/v1/files', files={'file': ('roster.xlsx', path.read_bytes())}).json()
    result = setup.post('/v1/analyze', json=dict(question='정지우의 주휴수당 계산해줘',
        reference_date='2026-12-14', file_ids=[uploaded['file_id']],
        file_access_tokens={uploaded['file_id']: uploaded['access_token']})).json()
    assert result['status'] == 'needs_input'
    assert result['payroll']['provisional_weekly_hours'] == {
        '2026-12-14': '8', '2026-12-21': '6.4'}
    assert result['payroll']['requested_amount'] == 172800
    assert '172,800원' in result['answer']
    assert '일요일에 실제 근무한 시간은 주휴 유급시간에 넣지 않았습니다' in result['answer']
    assert any('소정근로시간' in item for item in result['missing_inputs'])
    confirmed = follow(setup, result, '맞아요')
    assert confirmed['status'] == 'partial'
    assert confirmed['payroll']['requested_amount'] == 172800
    assert 'provisional_weekly_hours' not in confirmed['payroll']
    assert confirmed['missing_inputs'] == []


def test_weekly_request_after_name_prompt_waits_for_paid_hours(setup):
    path = Path(__file__).resolve().parents[2]/'outputs/01a25d43-roster-test/근무표_변환.xlsx'
    if not path.exists(): pytest.skip('local converted source unavailable')
    uploaded = setup.post('/v1/files', files={'file': ('roster.xlsx', path.read_bytes())}).json()
    result = setup.post('/v1/analyze', json=dict(question='여기서 주휴수당 계산해줘',
        reference_date='2026-12-14', file_ids=[uploaded['file_id']],
        file_access_tokens={uploaded['file_id']: uploaded['access_token']})).json()
    assert result['status'] == 'needs_input'
    result = follow(setup, result, '박서연')
    assert result['status'] == 'needs_input'
    assert result['payroll'].get('requested_amount') is None
    assert '주휴 유급시간' in result['answer']
    assert '0원' not in result['answer']
    result = follow(setup, result, '주휴는 각 주 8시간씩')
    assert result['payroll']['requested_amount'] == 192000


def test_broad_allowance_question_routes_once_and_default_is_explicit(setup, tmp_path):
    result = start(setup, tmp_path, question='가상나 근무수당 계산해줘')
    assert result['missing_inputs'][0].startswith('전체 근무임금과 연장근무 임금')
    result = follow(setup, result, '모르겠어. 기본 기준으로 답해줘')
    assert result['status'] == 'partial' and result['payroll']['requested_amount'] == 150000
    assert '전체 근무임금으로 가정' in result['answer']
    assert not any('전체 근무임금과' in item for item in result['missing_inputs'])
    again = setup.post('/v1/analyze/'+result['session_id']+'/continue',
                       json={'answer': '근무수당 다시 계산해줘', 'mode': 'question'}).json()
    assert again['payroll']['requested_amount'] == 150000
    assert not any('전체 근무임금과' in item for item in again['missing_inputs'])


def test_broad_allowance_without_name_asks_name_then_scope(setup, tmp_path):
    result = start(setup, tmp_path, question='근무수당 계산해줘')
    assert any('이름' in item for item in result['missing_inputs'])
    result = follow(setup, result, '가상가')
    assert result['missing_inputs'][0].startswith('전체 근무임금과 연장근무 임금')
    result = follow(setup, result, '연장')
    assert not any('전체 근무임금과' in item for item in result['missing_inputs'])
    result = follow(setup, result, '주휴·유급휴일은 제외')
    assert result['payroll']['requested_scope'] == 'overtime'
    assert result['payroll']['requested_amount'] == 0


def test_broad_new_request_during_other_clarification_still_asks_scope(setup, tmp_path):
    result = start(setup, tmp_path)
    assert any('주휴' in item for item in result['missing_inputs'])
    result = follow(setup, result, '근무수당 계산해줘')
    assert result['missing_inputs'][0].startswith('전체 근무임금과 연장근무 임금')
    result = follow(setup, result, '연장')
    assert not any('전체 근무임금과' in item for item in result['missing_inputs'])
    result = follow(setup, result, '주휴·유급휴일은 제외')
    assert result['payroll']['requested_amount'] == 0


def test_overtime_question_includes_base_and_premium_only_for_overtime_hours(setup, tmp_path):
    result = start(setup, tmp_path, question='가상나의 연장근무수당 계산해줘')
    result = follow(setup, result, '주휴·유급휴일은 제외')
    assert result['payroll']['minutes']['work'] == 660
    assert result['payroll']['minutes']['overtime'] == 180
    assert result['payroll']['expected_amount'] == 150000  # all 11 hours plus premium
    assert result['payroll']['requested_amount'] == 54000  # overtime 3h × 12000 × 1.5
    calc = result['matched_issues'][2]['calculations'][0]
    assert calc['expected_amount'] == 54000
    assert calc['rows'] == [['overtime_base', '36000'], ['overtime_premium', '18000.0']]
    assert '연장근무 3시간 0분' in result['answer']


def test_missing_name_and_rate_followup(setup, tmp_path):
    result = start(setup, tmp_path, question='근무표 임금 계산', rate=False)
    assert not result['payroll']['records']
    assert result['answer'] == '근무표를 확인했습니다. 계산할 분의 이름을 한 명 알려주세요.'
    result = follow(setup, result, '가상가')
    assert result['payroll']['records'] and result['payroll']['hourly_wage'] is None
    assert result['answer'] == '선택한 분의 근무기록으로 계산을 이어갑니다. 아래 추가 조건을 확인해 주세요.'
    assert any('시급' in item for item in result['missing_inputs'])
    saved = ''.join(p.read_text(encoding='utf8') for p in (tmp_path/'sessions').glob('*.json'))
    assert '가상가' not in saved
    result = follow(setup, result, '시급 12,000원, 주휴·유급휴일은 제외')
    assert result['payroll']['expected_amount'] == 96000
    assert not result['payroll']['rate_from_document']
    assert not any(fact['field'] == 'hourly_wage' for fact in result['matched_issues'][2]['document_evidence'])


def test_unknown_paid_hours_returns_provisional_total_and_recalculates(setup, tmp_path):
    result = start(setup, tmp_path)
    result = follow(setup, result, '잘 모르겠어요')
    assert result['status'] == 'partial' and result['payroll']['expected_amount'] == 96000
    assert set(result['payroll']['provisional_paid_defaults']) == {'주휴 유급시간', '유급휴일 시간'}
    assert '실제 시간을 알려주시면 재계산' in result['answer']
    result = follow(setup, result, '주휴는 각 주 8시간씩, 유급휴일은 총 8시간')
    assert result['payroll']['expected_amount'] == 288000
    result = follow(setup, result, '가상나로 계산해줘')
    assert result['missing_inputs'] and not result['payroll'].get('expected_amount')
    result = follow(setup, result, '근무분만')
    assert result['payroll']['expected_amount'] == 150000  # 11h base + 3h x .5 premium


@pytest.mark.parametrize('answer', ['둘 다 빼줘', '주휴랑 유급휴일 모두 제외해줘',
                                    '전부 안 넣어줘', '그건 제외해줘'])
def test_natural_exclusion_uses_pending_paid_context(setup, tmp_path, answer):
    result = start(setup, tmp_path)
    worker = result['payroll']['worker_id']
    result = follow(setup, result, answer)
    assert result['payroll']['worker_id'] == worker
    assert result['payroll']['expected_amount'] == 96000
    assert result['missing_inputs'] == []


def test_include_without_hours_uses_provisional_defaults_and_recalculates(setup, tmp_path):
    result = start(setup, tmp_path)
    assert result['answer'].startswith('근무표 기준 세전 잠정 근무수당은 ')
    result = follow(setup, result, '포함해줘')
    assert result['answer'].startswith('근무표 기준 세전 잠정 근무수당은 ')
    assert result['status'] == 'partial' and result['payroll']['expected_amount'] == 96000
    assert len(result['payroll']['provisional_paid_defaults']) == 2
    result = follow(setup, result, '주휴는 각 주 8시간씩, 유급휴일은 총 8시간')
    assert result['payroll']['expected_amount'] == 288000
    assert not result['payroll'].get('provisional_paid_defaults')


def test_vague_include_with_multiple_missing_conditions_asks_which_one(setup, tmp_path):
    result = start(setup, tmp_path, rate=False)
    result = follow(setup, result, '가상가')
    assert result['missing_inputs']
    result = follow(setup, result, '포함해줘')
    assert any('시급' in item for item in result['missing_inputs'])
    assert 'expected_amount' not in result['payroll']
    result = follow(setup, result, '시급 12,000원')
    assert result['payroll']['expected_amount'] == 96000
    assert result['payroll']['provisional_paid_defaults']


def test_roster_evidence_uses_masked_source_cells_not_reconstructed_quote(setup, tmp_path):
    result = start(setup, tmp_path)
    facts = result['matched_issues'][2]['document_evidence']
    work = next(fact for fact in facts if fact['field'] == 'work_hours')
    assert work['value'] == '480' and work['value_basis'] == 'derived'
    assert '가상가' not in work['raw_text'] and '09:00' in work['raw_text']
    assert '휴게 제외' not in work['raw_text']
    assert work['page'] > 0
    assert work['highlight_terms'] == ['2026-12-14', '09:00', '18:00', '12:00-13:00']
    preview = import_module('1_agent_backend.api.document_preview')
    path = tmp_path/'test.xlsx'
    boxes = preview.evidence_boxes(path, work['page'], work['raw_text'], work['highlight_terms'])
    assert len(boxes) == 4 and all(0 < box['width'] < 0.9 for box in boxes)
    assert preview.evidence_boxes(path, work['page'], work['raw_text'], ['문서에 없는 값']) == []
    rate = next(fact for fact in facts if fact['field'] == 'hourly_wage')
    assert '통상시급 12,000원' in rate['raw_text']
    assert '문서 셀 또는 추가 답변' not in rate['raw_text']


def test_pdf_roster_evidence_carries_source_terms_without_worker_name():
    sheet = import_module('3_analytics.roster_readers')._sheet(
        'pdf/1/table1', [
            ['이름', '날짜', '출근', '퇴근', '휴게'],
            ['가상가', '2026-12-14', '09:00', '18:00', '12:00-13:00'],
        ], pages={1: 1, 2: 1}, basis='pdf_page')
    worker_id = dialogue.identity('가상가', 'local-token')
    data = {'worker_id': worker_id, 'records': [{
        'off': False, 'date': '2026-12-14', 'work_minutes': 480,
        'source': {'part': 'pdf/1/table1', 'row': 2, 'cell': 'B2'},
    }]}
    facts, _ = adapter._evidence([sheet], data, 'test-file', 'local-token')
    assert len(facts) == 1
    assert facts[0]['value_basis'] == 'derived'
    assert facts[0]['highlight_terms'] == ['2026-12-14', '09:00', '18:00', '12:00-13:00']
    assert facts[0]['source_part'] == 'pdf/1/table1' and facts[0]['source_cell'] == 'B2'
    assert '가상가' not in str(facts)


def test_completed_calculation_keeps_context_for_correction(setup, tmp_path):
    result = start(setup, tmp_path)
    result = follow(setup, result, '그건 제외해줘')
    assert result['payroll']['expected_amount'] == 96000
    assert result['session_id']
    result = follow(setup, result, '이번에는 포함해줘')
    assert result['status'] == 'partial'
    assert result['payroll']['expected_amount'] == 96000
    assert result['payroll']['provisional_paid_defaults']
    result = follow(setup, result, '주휴는 매주 8시간, 유급휴일은 총 8시간')
    assert result['payroll']['expected_amount'] == 288000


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


def test_roster_law_refs_use_verified_paragraphs(monkeypatch):
    source = dict(law='근로기준법', article='제55조', url='https://www.law.go.kr/example',
                  verified='verified', summary='공식 조문')
    tools = import_module('1_agent_backend.agent.tools')
    monkeypatch.setattr(tools, 'get_registered_tools', lambda: {'search_law_articles':
        lambda **kwargs: {'sources': [source], 'data': {'articles': [
            {**source, 'text': '① 첫째 항\n② 둘째 항\n1. 항 아래 호'}]}}})
    refs = adapter._public_laws('2026-12-14')
    assert [ref['article'] for ref in refs] == ['제55조 제1항', '제55조 제2항']
    assert all(ref['verified'] == 'verified' for ref in refs)


def test_formula_followup_keeps_verified_law_refs(setup, tmp_path, monkeypatch):
    ref = {'law': '근로기준법', 'article': '제55조 제1항',
           'url': 'https://www.law.go.kr/example', 'verified': 'verified'}
    monkeypatch.setattr(adapter, '_public_laws', lambda *args: [ref])
    first = start(setup, tmp_path, question='나 가상가인데 이거 보고 내거 정리 해줘')
    formula = follow(setup, first, '계산식 보기')
    assert formula['law_lookup_status'] == 'verified'
    assert any(ref in issue['law_refs'] for issue in formula['matched_issues'])


def test_personal_hourly_rate_column_is_selected_locally(tmp_path):
    path = tmp_path/'test.xlsx'
    workbook(path, [['이름', '날짜', '출근', '퇴근', '휴게', '시급(원)'],
        ['가상가', '2026-12-14', '09:00', '18:00', '12:00-13:00', '12000'],
        ['가상나', '2026-12-14', '09:00', '18:00', '12:00-13:00', '14000']])
    result, _ = dialogue.calculate(path, '가상가 임금', 'local-token')
    assert result['data']['hourly_wage'] == '12000'
    sheets = import_module('3_analytics.roster_readers').read_roster(path)
    facts, _ = adapter._evidence(sheets, result['data'], 'test-file', 'local-token')
    cited_rate = next(fact for fact in facts if fact['field'] == 'hourly_wage')
    assert '12000' in cited_rate['raw_text'] and '14000' not in cited_rate['raw_text']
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
