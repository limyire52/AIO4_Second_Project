"""Common JSON structure/provenance, failed rows, privacy and old calculation API."""
from importlib import import_module
import json

import pytest
from test_roster_office import workbook, settings
from test_roster_documents import hwp, hwpx, ROWS, NOTES

common=import_module('3_analytics.work_records')
engine=import_module('3_analytics.roster_payroll')
readers=import_module('3_analytics.roster_readers')


@pytest.mark.parametrize('suffix,writer',[('.xlsx',lambda p:workbook(p,[[n] for n in NOTES]+ROWS)),
    ('.hwp',hwp),('.hwpx',hwpx)])
def test_real_formats_return_same_schema_and_values(tmp_path,suffix,writer):
    path=tmp_path/('roster'+suffix);writer(path)
    result=common.parse_work_records(path,file_id='test-file',identity_key='server-key')
    assert result['status']=='success',result
    data=result['data'];assert data['schema_version']=='1.0' and data['complete']
    assert len(data['records'])==2
    a,b=data['records']
    assert a['worker_id']!=b['worker_id']
    assert sorted(r['work_minutes'] for r in data['records'])==[480,660]
    for record in data['records']:
        assert record['date']=='2026-12-14'
        assert record['check_in']=='09:00' and record['hourly_wage']=='12000'
        assert record['source']['file_id']=='test-file'
        assert record['source']['row'] and record['source']['part']
        assert record['needs_review'] and record['review_reasons']
        assert not record['missing_fields']
    if suffix=='.xlsx': assert a['source']['sheet']=='근무표'
    assert '가상가' not in json.dumps(result,ensure_ascii=False)
    again=common.parse_work_records(path,file_id='test-file',identity_key='server-key')
    assert again==result


def test_failed_and_unbound_rows_remain_and_legacy_total_is_withheld(tmp_path):
    path=tmp_path/'incomplete.xlsx'
    workbook(path,[ROWS[0],ROWS[1],['가상가','2026-12-15','09:00','18:00','누락'],
        ['','2026-12-16','09:00','18:00','12:00-13:00']])
    result=common.parse_work_records(path,identity_key='server-key')
    assert result['status']=='missing_input'
    records=result['data']['records']
    assert len(records)==3
    assert any(r['worker_id'] is None for r in records)
    bad=next(r for r in records if r['date']=='2026-12-15')
    assert bad['work_minutes'] is None and bad['status']=='incomplete'
    assert 'breaks' in bad['missing_fields']
    assert {'missing_worker','unparsed_shift'} <= {i['code'] for i in result['data']['issues']}
    old=engine.calculate_roster(path,'가상가',settings())
    assert old['status']=='missing_input' and 'expected_amount' not in old['data']
    assert len(old['data']['work_records']['records'])==3


def test_horizontal_failed_day_does_not_hide_later_days(tmp_path):
    path=tmp_path/'horizontal.xlsx'
    workbook(path,[['이름','2026-12-14','2026-12-15','2026-12-16'],
        ['가상가','09:00-18:00 (휴게 12:00-13:00)','판독 불가','09:00-18:00 (휴게 12:00-13:00)']])
    result=common.parse_work_records(path,identity_key='server-key')
    assert len(result['data']['records'])==3
    assert len({r['record_id'] for r in result['data']['records']})==3
    assert {r['source']['cell'] for r in result['data']['records']}=={'B2','C2','D2'}
    assert result['status']=='missing_input'


@pytest.mark.parametrize('fmt,basis,page',[('pdf','pdf_page',2),('image','image',1)])
def test_page_sources_and_ocr_review_have_identical_keys(fmt,basis,page):
    sheet=readers._sheet('test',ROWS,pages={1:page,2:page,3:page},basis=basis,method='ocr' if fmt=='image' else 'text')
    events=[];engine._records([sheet],'가상가',engine.Options(),observations=events)
    data=common.normalize(events,[sheet],source_format=fmt,worker_id='worker_test')
    record=data['records'][0]
    assert record['source']['page']==page
    assert record['source']['block'] is None and record['source']['sheet'] is None
    assert record['hourly_wage'] is None and 'hourly_wage' in record['missing_fields']
    if fmt=='image':assert 'ocr_verification_required' in record['review_reasons']
    assert record['source']['box'] is None  # no invented coordinates


def test_real_pdf_and_image_use_common_public_tool(tmp_path):
    from pathlib import Path
    import pymupdf
    source=Path('C:/Users/Playdata/Downloads/근무표.pdf')
    if not source.exists() or not readers._local_ocr_ready():pytest.skip('local source/OCR models unavailable')
    pdf=common.parse_work_records(source,file_id='pdf-test',identity_key='server-key')
    assert len(pdf['data']['records'])==70
    assert {r['source']['page'] for r in pdf['data']['records']}=={1,2}
    image=tmp_path/'roster.png'
    with pymupdf.open(source) as doc:
        doc[0].get_pixmap(matrix=pymupdf.Matrix(200/72,200/72),alpha=False).save(image)
    result=common.parse_work_records(image,file_id='image-test',identity_key='server-key')
    assert len(result['data']['records'])==35
    assert set(pdf['data']['records'][0])==set(result['data']['records'][0])
    assert result['status']=='missing_input'  # OCR is never silently approved
    assert all(r['source']['page']==1 for r in result['data']['records'])
    assert all(r['source']['source_format']=='image' for r in result['data']['records'])
    assert all('ocr_verification_required' in r['review_reasons'] for r in result['data']['records'])


def test_conversation_record_ids_stay_stable(tmp_path):
    path=tmp_path/'stable.xlsx';workbook(path,ROWS)
    dialogue=import_module('3_analytics.roster_conversation')
    first,state=dialogue.calculate(path,'가상가','server-key',manual=settings())
    second,_=dialogue.calculate(path,'','server-key',previous=state,answer='확인')
    a=first['data']['work_records']['records'][0]
    b=second['data']['work_records']['records'][0]
    assert a['record_id']==b['record_id']
    assert a['worker_id']==first['data']['worker_id']==b['worker_id']


def test_all_names_missing_still_returns_unbound_record(tmp_path):
    path=tmp_path/'unbound.xlsx'
    workbook(path,[ROWS[0],['','2026-12-14','09:00','18:00','12:00-13:00']])
    result=common.parse_work_records(path,identity_key='server-key')
    assert result['status']=='missing_input'
    record=result['data']['records'][0]
    assert record['worker_id'] is None and record['date']=='2026-12-14'
    assert record['hourly_wage'] is None
    assert 'worker_id' in record['missing_fields']


@pytest.mark.parametrize('duplicate_header',[False,True])
def test_calculation_and_common_result_agree_on_ambiguous_records(tmp_path,duplicate_header):
    path=tmp_path/'ambiguous.xlsx'
    if duplicate_header:
        rows=[['이름','날짜','출근','출근시각','퇴근','휴게'],
            ['가상가','2026-12-14','09:00','10:00','18:00','12:00-13:00']]
    else:
        rows=[ROWS[0],ROWS[1],ROWS[1]]
    workbook(path,rows)
    result=engine.calculate_roster(path,'가상가',settings())
    assert result['status']=='missing_input'
    assert 'expected_amount' not in result['data']
    normalized=result['data']['work_records']
    assert normalized['records']  # preserve observations for original review
    assert normalized['complete'] is False
    assert any(i['code']=='record_review_required' for i in normalized['issues'])
    assert all('record_review_required' in r['review_reasons'] for r in normalized['records'])
