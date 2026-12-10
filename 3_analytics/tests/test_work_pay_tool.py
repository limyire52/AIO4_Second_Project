"""Independent Decimal expectations and M1-facing Tool safety/compatibility."""
from decimal import Decimal as D
from importlib import import_module
import json

import pytest
from test_roster_office import workbook, settings
from test_roster_documents import hwp, hwpx

tool=import_module('3_analytics.work_pay_tool')
common=import_module('3_analytics.work_records')


def fixture(path):
    workbook(path,[['이름','날짜','출근','퇴근','휴게'],
        ['가상가','2026-12-14','09:00','21:00','12:00-13:00'],
        ['가상가','2026-12-15','22:00','06:00','02:00-03:00'],
        ['가상가','2026-12-20','09:00','20:00','12:00-13:00'],
        ['가상나','2026-12-14','09:00','18:00','12:00-13:00']])


def call(path,items,**kwargs):
    args=dict(person={'name':'가상가'},start_date='2026-12-14',end_date='2026-12-20',items=items,
        conditions=settings(overnight_confirmed=True,holiday_dates=['2026-12-20']),
        identity_key='server-only',file_id='test-file')
    args.update(kwargs)
    return tool.calculate_work_pay(path,**args)


@pytest.mark.parametrize('item,expected',[
    ('total',D(12000)*(11+7+10)+D(12000)*3*D('.5')+D(12000)*7*D('.5')+D(12000)*(8*D('.5')+2)),
    ('base',D(12000)*28),('overtime_premium',D(12000)*3*D('.5')),
    ('overtime_pay',D(12000)*3*D('1.5')),('night_premium',D(12000)*7*D('.5')),
    ('holiday_premium',D(12000)*(8*D('.5')+2)),('holiday_pay',D(12000)*(8*D('1.5')+2*2)),
    ('weekly_paid',D(0)),('other_paid',D(0))])
def test_requested_item_only_and_no_identity_leak(tmp_path,item,expected):
    path=tmp_path/'mixed.xlsx';fixture(path)
    result=call(path,[item])
    assert result['status']=='success',result
    assert result['data']['expected_amount']==int(expected)
    assert len(result['data']['calculations'])==1
    assert result['data']['calculations'][0]['item']==item
    serialized=json.dumps(result,ensure_ascii=False)
    assert all(value not in serialized for value in ['가상가','가상나','server-only',str(path)])
    assert all(r['source']['file_id']=='test-file' for r in result['data']['work_records']['records'])


def test_common_worker_id_selects_same_person(tmp_path):
    path=tmp_path/'mixed.xlsx';fixture(path)
    parsed=common.parse_work_records(path,identity_key='server-only')
    worker=next(r['worker_id'] for r in parsed['data']['records'] if r['check_out']=='21:00')
    result=call(path,['total'],person={'worker_id':worker})
    assert result['status']=='success'
    assert result['data']['worker_id']==worker
    assert result['data']['expected_amount']==468000


def test_separate_views_never_produce_an_implicit_sum(tmp_path):
    path=tmp_path/'mixed.xlsx';fixture(path)
    result=call(path,['overtime_pay','overtime_premium'])
    assert result['status']=='success'
    assert 'expected_amount' not in result['data']
    assert result['data']['can_sum_items'] is False
    assert [c['expected_amount'] for c in result['data']['calculations']]==[54000,18000]


@pytest.mark.parametrize('kwargs',[
    {'items':['night']},{'items':['total','base']},{'items':['base','base']},
    {'person':{'name':'가상가','worker_id':'bad'}},{'person':{'worker_id':'bad'},'identity_key':None},
    {'conditions':{'start_date':'2026-12-14'}}, {'conditions':{'ocr_confirmed':'yes'}},
    {'start_date':'2026-12-21','end_date':'2026-12-14'},
    {'person':{'name':'없는사람'}},{'conditions':{}},
    {'identity_key':'wrong-key','person':{'worker_id':'worker_invalid'}}])
def test_missing_or_ambiguous_requests_do_not_return_amount(tmp_path,kwargs):
    path=tmp_path/'mixed.xlsx';fixture(path)
    result=call(path,['total'],**{k:v for k,v in kwargs.items() if k!='items'}) if 'items' not in kwargs else call(path,kwargs['items'])
    assert result['status'] in ('error','missing_input')
    assert not result['data']['calculations']
    assert 'expected_amount' not in result['data']


def test_period_and_comma_rate(tmp_path):
    path=tmp_path/'mixed.xlsx';fixture(path)
    result=call(path,['overtime_pay'],start_date='2026-12-14',end_date='2026-12-14',
        conditions=settings(hourly_wage='12,000',overnight_confirmed=True,holiday_dates=['2026-12-20']))
    assert result['data']['expected_amount']==54000
    assert len(result['data']['work_records']['records'])==1


@pytest.mark.parametrize('suffix,writer',[('.hwp',hwp),('.hwpx',hwpx)])
def test_hangul_formats(tmp_path,suffix,writer):
    path=tmp_path/('roster'+suffix);writer(path)
    result=call(path,['base'])
    assert result['status']=='success',result
    assert result['data']['expected_amount']==96000


def test_incomplete_records_keep_evidence_and_withhold_amount(tmp_path):
    path=tmp_path/'missing.xlsx'
    workbook(path,[['이름','날짜','출근','퇴근','휴게'],
        ['가상가','2026-12-14','09:00','18:00','12:00-13:00'],
        ['','2026-12-15','09:00','18:00','12:00-13:00']])
    result=call(path,['total'])
    assert result['status']=='missing_input'
    assert result['data']['work_records']['complete'] is False
    assert not result['data']['calculations']


def test_ocr_needs_explicit_confirmation_even_when_calculation_is_ready(tmp_path,monkeypatch):
    path=tmp_path/'mock-image.png'
    readers=import_module('3_analytics.roster_readers')
    sheets=[readers._sheet('image/1',[
        ['이름','날짜','출근','퇴근','휴게'],
        ['가상가','2026-12-14','09:00','21:00','12:00-13:00']],
        pages={1:1,2:1},basis='image',method='ocr')]
    monkeypatch.setattr(readers,'read_roster',lambda p:sheets)
    pending=call(path,['overtime_pay'])
    assert pending['status']=='missing_input'
    assert pending['data']['calculations']==[]
    assert 'expected_amount' not in pending['data']
    assert pending['data']['work_records']['records'][0]['source']['page']==1
    confirmed=call(path,['overtime_pay'],conditions=settings(ocr_confirmed=True))
    assert confirmed['status']=='success'
    assert confirmed['data']['expected_amount']==54000


def test_partial_week_uses_earlier_uploaded_days(tmp_path):
    path=tmp_path/'week.xlsx'
    workbook(path,[['이름','날짜','출근','퇴근','휴게'],
        *[['가상가',f'2026-12-{day}','09:00','18:00','12:00-13:00'] for day in range(14,20)]])
    result=call(path,['overtime_pay'],start_date='2026-12-19',end_date='2026-12-19')
    assert result['status']=='success'
    assert result['data']['expected_amount']==int(D(12000)*8*D('1.5'))
    assert len(result['data']['work_records']['records'])==1


def test_confirmed_paid_hours_and_selected_week(tmp_path):
    path=tmp_path/'paid.xlsx'
    workbook(path,[['이름','날짜','출근','퇴근','휴게'],
        ['가상가','2026-12-14','09:00','18:00','12:00-13:00'],
        ['가상가','2026-12-21','09:00','18:00','12:00-13:00']])
    options=settings(weekly_paid_hours={'2026-12-14':'8','2026-12-21':'4'},other_paid_hours='8')
    pending=call(path,['weekly_paid'],conditions=options)
    assert pending['status']=='missing_input' and not pending['data']['calculations']
    result=call(path,['weekly_paid','other_paid'],conditions={**options,'paid_period_confirmed':True})
    assert result['status']=='success'
    assert [c['expected_amount'] for c in result['data']['calculations']]==[96000,96000]


def test_amount_rounding_uses_decimal_final_half_up(tmp_path):
    path=tmp_path/'decimal.xlsx'
    workbook(path,[['이름','날짜','출근','퇴근','휴게'],
        ['가상가','2026-12-14','09:00','10:00','없음']])
    result=call(path,['base'],conditions=settings(hourly_wage='12000.5'))
    assert result['status']=='success'
    assert result['data']['expected_amount']==12001
    assert D(result['data']['calculations'][0]['exact_amount'])==D('12000.5')


def test_real_pdf_selects_person_week_and_item():
    from pathlib import Path
    path=Path('C:/Users/Playdata/Downloads/근무표.pdf')
    if not path.is_file():pytest.skip('local user PDF unavailable')
    result=call(path,['overtime_pay'],person={'name':'이도윤'})
    assert result['status']=='success',result
    assert result['data']['expected_amount']==54000
    assert len(result['data']['work_records']['records'])==7
    assert {r['source']['page'] for r in result['data']['work_records']['records']}=={1}
    assert '이도윤' not in json.dumps(result,ensure_ascii=False)
