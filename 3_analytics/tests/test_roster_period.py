"""Explicit inclusive date selection; full-week context must not disappear."""
from importlib import import_module
import pytest
from test_roster_office import workbook, settings

engine=import_module('3_analytics.roster_payroll')


def fixture(path):
    workbook(path,[['이름','날짜','출근','퇴근','휴게'],
        *[['가상가',f'2026-12-{day}','09:00','18:00','12:00-13:00'] for day in [14,15,16,17,18,19,21]]])


@pytest.mark.parametrize('start,end,amount,count',[
    ('2026-12-14','2026-12-14',96000,1),
    ('2026-12-14','2026-12-20',624000,6),
    ('2026-12-21','2026-12-27',96000,1),
    ('2026-12-19','2026-12-19',144000,1)])
def test_period_and_weekly_context(tmp_path,start,end,amount,count):
    path=tmp_path/'period.xlsx';fixture(path)
    result=engine.calculate_roster(path,'가상가',settings(start_date=start,end_date=end))
    assert result['status']=='success',result['missing_inputs']
    assert result['data']['expected_amount']==amount
    assert len(result['data']['records'])==count
    assert len(result['data']['work_records']['records'])==count
    assert all(start<=r['date']<=end for r in result['data']['records'])
    assert result['data']['period']['excluded_records']==7-count


@pytest.mark.parametrize('changes',[{'start_date':'2026-12-14'}, {'end_date':'2026-12-20'},
    {'start_date':'2026-12-21','end_date':'2026-12-14'},
    {'start_date':'2026-02-30','end_date':'2026-03-01'},
    {'start_date':'2026-1-1','end_date':'2026-12-20'},
    {'start_date':'2027-01-01','end_date':'2027-01-07'}])
def test_invalid_or_empty_period_never_returns_total(tmp_path,changes):
    path=tmp_path/'period.xlsx';fixture(path)
    result=engine.calculate_roster(path,'가상가',settings(**changes))
    assert result['status']=='missing_input'
    assert 'expected_amount' not in result['data']


def test_paid_hours_need_period_confirmation_and_exclude_other_weeks(tmp_path):
    path=tmp_path/'paid.xlsx';fixture(path)
    opts=settings(start_date='2026-12-21',end_date='2026-12-27',
        weekly_paid_hours={'2026-12-14':'8','2026-12-21':'8'},other_paid_hours='8')
    result=engine.calculate_roster(path,'가상가',opts)
    assert result['status']=='missing_input' and 'expected_amount' not in result['data']
    result=engine.calculate_roster(path,'가상가',{**opts,'paid_period_confirmed':True})
    assert result['status']=='success'
    assert result['data']['expected_amount']==288000
    assert result['data']['components']['weekly_paid']=='96000'


def test_omitted_period_keeps_existing_total(tmp_path):
    path=tmp_path/'all.xlsx';fixture(path)
    result=engine.calculate_roster(path,'가상가',settings())
    assert result['status']=='success' and result['data']['expected_amount']==720000


def test_overnight_is_selected_by_start_day(tmp_path):
    path=tmp_path/'night.xlsx'
    workbook(path,[['이름','날짜','출근','퇴근','휴게'],
        ['가상가','2026-12-14','22:00','06:00','02:00-03:00']])
    result=engine.calculate_roster(path,'가상가',settings(start_date='2026-12-14',end_date='2026-12-14',overnight_confirmed=True))
    assert result['status']=='success'
    assert result['data']['minutes']['work']==420
    assert result['data']['period']['basis']=='shift_start_date'


def test_dialogue_manual_dates_are_forwarded(tmp_path):
    path=tmp_path/'dialogue.xlsx';fixture(path)
    dialogue=import_module('3_analytics.roster_conversation')
    result,state=dialogue.calculate(path,'가상가','server-key',manual=settings(start_date='2026-12-21',end_date='2026-12-27'))
    assert result['data']['expected_amount']==96000
    assert state['options']['start_date']=='2026-12-21'
