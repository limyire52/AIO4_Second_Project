"""Explicit dialogue dates and numeric corrections must change actual totals."""
from importlib import import_module
import pytest
from test_roster_office import workbook,settings

d=import_module('3_analytics.roster_conversation')


@pytest.fixture
def path(tmp_path):
    p=tmp_path/'roster.xlsx'
    workbook(p,[['이름','날짜','출근','퇴근','휴게'],
        ['가상가','2026-12-14','09:00','18:00','12:00-13:00'],
        ['가상가','2026-12-15','09:00','18:00','12:00-13:00']])
    return p


@pytest.mark.parametrize('text,expected',[
    ('2026-12-14 하루만 계산',96000),
    ('2026년 12월 15일만 계산',96000),
    ('2026-12-14부터 2026-12-15까지 계산',192000),
    ('계산 기간: 2026-12-14 ~ 2026-12-14',96000)])
def test_question_period(path,text,expected):
    result,_=d.calculate(path,'가상가 '+text,'key',manual=settings())
    assert result['status']=='success',result['missing_inputs']
    assert result['data']['expected_amount']==expected
    assert result['data']['period']['selected_records']==expected//96000


def test_followup_period_then_rate_correction_preserves_range(path):
    _,state=d.calculate(path,'가상가 계산','key',manual=settings())
    result,state=d.calculate(path,'','key',state,'2026-12-14 하루만')
    assert result['data']['expected_amount']==96000
    result,state=d.calculate(path,'','key',state,'시급 12000원이 아니라 시급 15000원')
    assert result['data']['expected_amount']==120000
    assert state['options']['start_date']=='2026-12-14'


@pytest.mark.parametrize('text', ['시급 12000원이 아니라 시급 15000원','시급 12,000원 말고 15,000원',
    '시급 12000원이 아니고 15000원'])
def test_rate_correction(path,text):
    result,_=d.calculate(path,'가상가 '+text,'key',manual=settings())
    assert result['status']=='success'
    assert result['data']['expected_amount']==240000


@pytest.mark.parametrize('text,field,expected',[
    ('주휴는 8시간이 아니라 4시간, 유급휴일은 제외','weekly_paid_hours',{'2026-12-14':'4'}),
    ('주휴는 제외, 유급휴일은 8시간 말고 4시간','other_paid_hours','4')])
def test_paid_correction(path,text,field,expected):
    result,state=d.calculate(path,'가상가 '+text,'key',manual=settings())
    assert result['status']=='success',result['missing_inputs']
    assert state['options'][field]==expected
    assert result['data']['expected_amount']==240000


@pytest.mark.parametrize('text', ['시급 12000원이 아니에요','시급 12000원 또는 시급 15000원',
    '2026-12-15부터 2026-12-14까지 계산','2026-02-30 하루만 계산','2026-12-14부터 계산',
    '주휴는 8시간이 아니에요','유급휴일은 8시간 또는 4시간'])
def test_ambiguous_or_invalid_never_reuses_old_total(path,text):
    _,state=d.calculate(path,'가상가 계산','key',manual=settings())
    result,state=d.calculate(path,'','key',state,text)
    assert result['status']=='missing_input'
    assert 'expected_amount' not in result['data']
    # Unrelated text is not a confirmation or a resolution.
    result,_=d.calculate(path,'','key',state,'잘 모르겠어요')
    assert 'expected_amount' not in result['data']


def test_holiday_dates_are_not_calculation_period(path):
    result,state=d.calculate(path,'가상가 계산, 휴일 날짜: 2026-12-14','key',manual=settings())
    assert 'start_date' not in state['options'] or state['options']['start_date'] is None
    assert len(result['data']['records'])==2


def test_explicit_fix_resolves_only_its_own_pending_field(path):
    _,state=d.calculate(path,'가상가 계산','key',manual=settings())
    result,state=d.calculate(path,'','key',state,'시급 12000원 또는 시급 15000원')
    result,state=d.calculate(path,'','key',state,'2026-12-14부터')
    result,state=d.calculate(path,'','key',state,'시급 15000원')
    assert result['status']=='missing_input' and 'period' in state['answer_errors']
    assert 'rate' not in state['answer_errors']
    result,state=d.calculate(path,'','key',state,'2026-12-14 하루만')
    assert result['status']=='success'
    assert result['data']['expected_amount']==120000


def test_paid_correction_followup_and_resolution(path):
    _,state=d.calculate(path,'가상가 계산','key',manual=settings())
    result,state=d.calculate(path,'','key',state,'주휴는 8시간, 유급휴일은 제외')
    assert result['data']['expected_amount']==288000
    result,state=d.calculate(path,'','key',state,'주휴는 8시간이 아니에요')
    assert result['status']=='missing_input'
    result,state=d.calculate(path,'','key',state,'주휴는 8시간이 아니라 4시간')
    assert result['status']=='success' and result['data']['expected_amount']==240000


def test_failed_correction_does_not_mutate_previous_session(path):
    from copy import deepcopy
    _,state=d.calculate(path,'가상가 계산','key',manual=settings())
    saved=deepcopy(state)
    _,new=d.calculate(path,'','key',state,'시급 12000원이 아니에요')
    assert state==saved and new['answer_errors']
