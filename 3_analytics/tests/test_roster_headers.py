"""Header spelling may vary; person selection and record safety must not."""
import json
from importlib import import_module

import pytest
from test_roster_office import workbook, settings
from test_roster_documents import hwpx, hwp

office = import_module('3_analytics.office_readers')
engine = import_module('3_analytics.roster_payroll')
dialogue = import_module('3_analytics.roster_conversation')


@pytest.mark.parametrize('name_label', ['이름','성 명','근무자','직 원 명','근로자 성명'])
@pytest.mark.parametrize('in_label,out_label', [('출근','퇴근'),('출근시각','퇴근시각'),('출근 시간','퇴근 시간')])
def test_vertical_aliases_keep_person_binding_and_masking(tmp_path,name_label,in_label,out_label):
    path = tmp_path/'aliases.xlsx'
    workbook(path, [[name_label,'근무 일자',in_label,out_label,'휴게 시간','통상 시급(원)'],
        ['가상가','2026-12-14','09:00','18:00','12:00-13:00','12000'],
        ['가상나','2026-12-14','09:00','21:00','12:00-13:00','15000']])
    result, _ = dialogue.calculate(path,'가상가의 임금 계산','test-only',manual=settings())
    assert result['status']=='success', result['missing_inputs']
    assert result['data']['expected_amount']==96000
    assert len(result['data']['records'])==1
    assert dialogue.document_info(office.read_workbook(path),'가상나')['options']['hourly_wage']=='15000'
    texts,*_=office.read_xlsx(path)
    assert all(name not in str(texts)+json.dumps(result,ensure_ascii=False) for name in ['가상가','가상나'])


def test_horizontal_alias_and_blank_name_safety(tmp_path):
    path=tmp_path/'horizontal.xlsx'
    workbook(path,[['근 무 자','2026-12-14','2026-12-15'],
        ['가상가','09:00-18:00 (휴게 12:00-13:00)','휴무'],
        ['','09:00-18:00 (휴게 12:00-13:00)','휴무']])
    result=engine.calculate_roster(path,'가상가',settings())
    assert result['status']=='missing_input'
    assert len(result['data']['records'])==2
    assert 'expected_amount' not in result['data']
    assert any('이름이 비어' in q for q in result['missing_inputs'])


def test_header_like_prose_is_not_a_name_header(tmp_path):
    path=tmp_path/'notes.xlsx'
    workbook(path,[['근무자 수','날짜','출근','퇴근','휴게'],
        ['가상가','2026-12-14','09:00','18:00','12:00-13:00']])
    assert not office.worker_names(office.read_workbook(path))
    assert engine.calculate_roster(path,'가상가',settings())['status']=='missing_input'


@pytest.mark.parametrize('suffix,write', [('.hwpx',hwpx),('.hwp',hwp)])
def test_hangul_readers_share_header_aliases(tmp_path,suffix,write):
    path=tmp_path/('aliases'+suffix)
    write(path,rows=[['근무자','근무 일자','출근시각','퇴근 시간','휴게 시간'],
        ['가상가','2026-12-14','09:00','18:00','12:00-13:00']])
    result,_=dialogue.calculate(path,'가상가','test-only',manual=settings())
    assert result['status']=='success',result['missing_inputs']
    assert result['data']['expected_amount']==96000


def test_conflicting_alias_columns_do_not_select_first_silently(tmp_path):
    path=tmp_path/'duplicate.xlsx'
    workbook(path,[['근무자','날짜','출근','출근시각','퇴근','휴게'],
        ['가상가','2026-12-14','09:00','10:00','18:00','12:00-13:00']])
    result=engine.calculate_roster(path,'가상가',settings())
    assert result['status']=='missing_input'
    assert 'expected_amount' not in result['data']
    assert any('중복' in q for q in result['missing_inputs'])


@pytest.mark.parametrize('value,role', [(' 성\n명：','name'),('출 근 시 각','in'),
    ('퇴근시간','out'),('통상 시급（원）','rate'),('근무자 수',None),('출근시간 합계',None),('가상가',None)])
def test_normalization_is_exact_and_does_not_change_values(value,role):
    header_role=import_module('3_analytics.roster_headers').header_role
    assert header_role(value)==role
