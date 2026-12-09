"""실제 DOCX ZIP/XML·이미지 파일을 공개 Tool로 읽고 마스킹·형식 호환을 검사한다."""
import json
import os
import zipfile
from types import SimpleNamespace
from xml.sax.saxutils import escape

import pytest
from PIL import Image, ImageDraw, ImageFont

from test_extract import ROOT, load, m3, assert_contract

NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
CONTENT_TYPES = '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'


@pytest.mark.parametrize('headers,rows', [
    (['지급항목','지급액(원)','공제항목','공제액(원)','비고'],
     [['본봉','2,500,000','국민연금보험료','112,500','당월분; 정산은 다음 달'],
      ['보너스','100,000','조합비','20,000','지급 조건은 별도 확인']]),
    (['공제액(원)','공제항목','지급액(원)','지급항목','비고'],
     [['112,500','국민연금보험료','2,500,000','본봉','당월분; 정산은 다음 달'],
      ['20,000','조합비','100,000','보너스','지급 조건은 별도 확인']]),
    (['구분','항목','금액(원)','비고'],
     [['지급','본봉','2,500,000','당월분; 정산은 다음 달'],
      ['공제','국민연금보험료','112,500','당월분; 정산은 다음 달'],
      ['지급','보너스','100,000','지급 조건은 별도 확인'],
      ['공제','조합비','20,000','지급 조건은 별도 확인']]),
])
def test_payslip_native_table_layouts_keep_category_amount_and_conditions(tmp_path,headers,rows):
    path=tmp_path/'payslip-layout.docx'
    write_docx(path,p('임금명세서')+table([headers]+rows))
    result=m3.extract_document_facts('payslip_layout',str(path))
    assert_contract(result)
    items=result['data']['statement_details']['line_items']
    assert {(i['category'],i['name'],i['amount']) for i in items}=={
        ('지급','본봉','2500000'),('공제','국민연금보험료','112500'),
        ('지급','보너스','100000'),('공제','조합비','20000')}
    assert len(items)==4
    assert all('별도 확인' in i['raw_text'] or '정산은 다음 달' in i['raw_text'] for i in items)
    assert all(i['needs_review'] for i in items)


def test_payslip_horizontal_names_and_explicit_won_unit(tmp_path):
    path=tmp_path/'horizontal-payslip.docx'
    write_docx(path,p('급여명세서')+table([
        ['기본급','건강보험료','지방소득세'],['250만원','90,000원','10,000원']]))
    result=m3.extract_document_facts('horizontal_pay',str(path))
    items=result['data']['statement_details']['line_items']
    assert {(i['category'],i['name'],i['amount']) for i in items}=={
        ('지급','기본급','2500000'),('공제','건강보험료','90000'),('공제','지방소득세','10000')}


def test_payslip_text_alias_conditions_and_unpaid_amount_survive():
    text='임금명세서\n본봉 250만원 (당월분)\n건강보험료 90000원 (전월 정산 포함)\n보너스 10만원 (미지급; 별도 확인)'
    result=m3._result([text],['text'],[])
    items=result['data']['statement_details']['line_items']
    assert len(items)==3
    assert {i['canonical_name'] for i in items if 'canonical_name' in i}=={'기본급','건강보험','상여금'}
    assert all('(' in i['raw_text'] for i in items)


@pytest.mark.parametrize('amount', ['20','20%','10,000 : 20,000'])
def test_payslip_unclear_units_and_multiple_values_are_not_guessed(tmp_path,amount):
    path=tmp_path/'ambiguous-payslip.docx'
    write_docx(path,p('급여명세서')+table([['구분','항목','금액'],['공제','조합비',amount]]))
    items=m3.extract_document_facts('ambiguous_pay',str(path))['data']['statement_details']['line_items']
    assert not items


def test_payslip_text_table_totals_repeated_rows_and_free_text_survive():
    text=('임금명세서\n구분 | 항목 | 금액(원) | 조건\n'
          '지급 | 본봉 | 2500000 | 당월분\n지급 | 보너스 | 100000 | 미지급분\n'
          '지급 | 보너스 | 100000 | 별도 재기재\n공제 | 건강보험료 | 90000 | 정산분\n'
          '지급 | 지급총액 | 2600000원 | 기재 합계\n공제 | 공제합계 | 90000 | 기재 합계\n'
          '지급 | 실지급액 | 2510000 | 기재 합계\n식대 200000원 (비과세 여부 확인)')
    result=m3._result([text],['text'],[])
    assert_contract(result)
    details=result['data']['statement_details']
    assert len(details['line_items'])==5
    assert details['critical_amounts']['gross_pay'][0]['value']=='2600000'
    assert '기재 합계' in details['critical_amounts']['gross_pay'][0]['raw_text']
    assert details['critical_amounts']['total_deduction'][0]['value']=='90000'
    assert details['critical_amounts']['net_pay'][0]['value']=='2510000'
    repeated=[i for i in details['line_items'] if i['name']=='보너스']
    assert len(repeated)==2 and repeated[0]['occurrence_id']!=repeated[1]['occurrence_id']
    assert all(i['automatic_sum_allowed'] is False for i in repeated)
    assert any(i['name']=='식대' and '비과세 여부 확인' in i['raw_text'] for i in details['line_items'])


@pytest.mark.parametrize('mutate', ['duplicate_header','merged','no_unit','private'])
def test_payslip_table_ambiguity_and_privacy(tmp_path,mutate):
    path=tmp_path/'guard-payslip.docx'
    headers=['구분','항목','금액(원)']
    rows=[['공제','조합비','20000']]
    if mutate=='duplicate_header':
        headers+=['금액(원)'];rows=[['공제','조합비','20000','30000']]
    if mutate=='no_unit':headers[-1]='금액'
    if mutate=='private':rows=[['공제','홍길동 조합비','20000']]
    body=table([headers]+rows)
    if mutate=='merged':body=body.replace('<w:tc>','<w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr>',1)
    write_docx(path,p('임금명세서')+p('근로자 성명: 홍길동')+body)
    result=m3.extract_document_facts('guard_pay',str(path))
    assert_contract(result)
    assert '홍길동' not in json.dumps(result,ensure_ascii=False)
    items=result['data']['statement_details']['line_items']
    if mutate=='private':assert len(items)==1 and items[0]['amount']=='20000'
    else:assert not items


def test_payslip_real_pdf_table_and_conditions(tmp_path):
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfgen import canvas
    pdfmetrics.registerFont(UnicodeCIDFont('HYSMyeongJo-Medium'))
    path=tmp_path/'payslip-table.pdf'
    pdf=canvas.Canvas(str(path))
    pdf.setFont('HYSMyeongJo-Medium',10)
    for index,line in enumerate(['임금명세서','구분 | 항목 | 금액(원) | 비고',
                                 '지급 | 본봉 | 2500000 | 당월분',
                                 '공제 | 건강보험료 | 90000 | 전월 정산 포함']):
        pdf.drawString(35,780-index*24,line)
    pdf.save()
    result=m3.extract_document_facts('real_payroll_pdf',str(path))
    assert_contract(result)
    assert result['status']=='success'
    items=result['data']['statement_details']['line_items']
    assert {(i['category'],i['name'],i['amount']) for i in items}=={
        ('지급','본봉','2500000'),('공제','건강보험료','90000')}
    assert any('전월 정산 포함' in i['raw_text'] for i in items)


def test_payslip_past_amount_excluded_but_unpaid_item_kept(tmp_path):
    path=tmp_path/'past-payslip.docx'
    write_docx(path,p('임금명세서')+table([['구분','항목','금액(원)','비고'],
        ['지급','보너스','100000','미적용'],['지급','보너스','200000','미지급']]))
    items=m3.extract_document_facts('past_pay',str(path))['data']['statement_details']['line_items']
    assert len(items)==1 and items[0]['amount']=='200000' and '미지급' in items[0]['raw_text']


@pytest.mark.parametrize('period', [
    '2026. 12. 1. ~ 2027. 12. 1.',
    '2026/12/01부터 2027/12/01까지',
    '2026-12-01 ~ 2027-12-01 (갱신은 별도 합의)',
    '2026년 12월 1일부터\n2027년 12월 1일까지 (수습 3개월)',
])
def test_contract_period_formats_preserve_source(period):
    result=m3._result(['근로계약서\n계약기간: '+period],['text'],[])
    assert_contract(result)
    periods=[f for f in result['data']['facts'] if f['field']=='contract_period']
    assert len(periods)==1
    assert periods[0]['value'].replace(' ','')=='2026-12-01~2027-12-01'
    assert period in periods[0]['raw_text']


def test_contract_vertical_table_and_inline_terms(tmp_path):
    path=tmp_path/'vertical.docx'
    write_docx(path,p('근로계약서')+table([
        ['계약기간','2026.12.01. ~ 2027.12.01. (갱신 별도 합의)'],
        ['근무장소','가상센터 (업무상 필요시 협의하여 변경)'],
        ['담당업무','교육 지원; 세부 업무는 별도 합의'],
        ['근로일','스케줄에 따른다'],['휴일','스케줄에 따르되 주휴일은 별도 확인'],
        ['근로시간','09시 30분부터 18시 30분까지 (탄력 변경시 사전 협의)'],
        ['휴게시간','12시부터 13시까지'],
        ['기본시급','10,320 원'],['주휴수당','2,064 원'],['총시급','12,384 원'],
    ])+p('근무장소: 별관 업무내용: 교육 보조'))
    result=m3.extract_document_facts('vertical',str(path))
    assert_contract(result)
    facts=result['data']['facts']
    for field,value in [('contract_period','2026-12-01~2027-12-01'),
                        ('workplace','가상센터 (업무상 필요시 협의하여 변경)'),
                        ('job_description','교육 지원; 세부 업무는 별도 합의'),
                        ('working_days','스케줄에 따른다'),('work_hours','09:30~18:30'),
                        ('break_time','12:00~13:00'),('base_hourly_wage','10320'),
                        ('weekly_holiday_allowance','2064'),('stated_hourly_total','12384'),
                        ('job_description','교육 보조')]:
        assert any(f['field']==field and f['value']==value for f in facts),(field,facts)
    work=next(f for f in facts if f['field']=='work_hours')
    assert '탄력 변경시 사전 협의' in work['raw_text']


@pytest.mark.parametrize('headers,values', [
    (['총시급','주휴수당','기본시급'],['12,384 원','2,064 원','10,320 원']),
    (['주휴수당','기본시급','합계'],['2,064 원','10,320 원','12,384 원']),
])
def test_contract_reordered_horizontal_wage_table(tmp_path,headers,values):
    path=tmp_path/'horizontal.docx'
    write_docx(path,p('근로계약서')+table([headers,values]))
    facts=m3.extract_document_facts('horizontal',str(path))['data']['facts']
    assert {f['field']:f['value'] for f in facts if f['field'] in m3.CONTRACT_MONEY_FIELDS}=={
        'base_hourly_wage':'10320','weekly_holiday_allowance':'2064','stated_hourly_total':'12384'}


def test_contract_open_period_and_unrelated_dates_are_not_joined():
    result=m3._result(['근로계약서\n계약기간: 2026년 12월 1일부터 기간의 정함이 없음\n'
                      '작성일: 2027년 12월 1일\n근무장소: 본관'],['text'],[])
    assert not any(f['field']=='contract_period' for f in result['data']['facts'])


@pytest.mark.parametrize('period', ['2026.12.01. ~ 2027.12.01.',
                                  '2026/12/01부터 2027/12/01까지',
                                  '2026년 12월 1일부터 2027년 12월 1일까지'])
def test_contract_date_variants_in_real_pdf(tmp_path,period):
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.cidfonts import UnicodeCIDFont
    from reportlab.pdfgen import canvas
    pdfmetrics.registerFont(UnicodeCIDFont('HYSMyeongJo-Medium'))
    path=tmp_path/'variant.pdf'
    pdf=canvas.Canvas(str(path))
    pdf.setFont('HYSMyeongJo-Medium',11)
    for index,line in enumerate(['근로계약서','계약기간: '+period,
                                 '근무장소: 가상센터 (변경시 협의)',
                                 '근로시간: 09:00~18:00 (변경시 협의)',
                                 '휴게시간: 12:00~13:00', '근로일: 스케줄에 따른다']):
        pdf.drawString(45,780-index*24,line)
    pdf.save()
    result=m3.extract_document_facts('pdf_variant',str(path))
    assert_contract(result)
    assert result['status']=='success'
    facts={f['field']:f for f in result['data']['facts']}
    assert facts['contract_period']['value'].replace(' ','')=='2026-12-01~2027-12-01'
    assert facts['workplace']['value']=='가상센터 (변경시 협의)'
    assert '변경시 협의' in facts['work_hours']['raw_text']
    assert facts['working_days']['value']=='스케줄에 따른다'


def test_vertical_weekly_allowance_without_hourly_basis_is_not_assumed(tmp_path):
    path=tmp_path/'monthly.docx'
    write_docx(path,p('근로계약서')+table([['월급','250만원'],['주휴수당','20만원']]))
    result=m3.extract_document_facts('monthly',str(path))
    assert not any(f['field']=='weekly_holiday_allowance' for f in result['data']['facts'])


def test_contract_merged_wage_headers_are_not_positionally_guessed(tmp_path):
    path=tmp_path/'merged.docx'
    body=table([['기본시급','주휴수당','계'],['10,320 원','2,064 원','12,384 원']])
    body=body.replace('<w:tc>','<w:tc><w:tcPr><w:gridSpan w:val="2"/></w:tcPr>',1)
    write_docx(path,p('근로계약서')+body)
    result=m3.extract_document_facts('merged',str(path))
    assert not any(f['field'] in m3.CONTRACT_MONEY_FIELDS for f in result['data']['facts'])
    assert result['data']['warnings']


def test_daily_contract_korean_period_text_terms_and_wage_table(tmp_path):
    path=tmp_path/'daily-contract.docx'
    body=(p('일용직 근로계약서')+p('제1조 (근로계약기간)')+
          p('2026년   12  월 1    일 부터 2027년 12 월 1 일 까지로 한다.')+
          p('제2조 (근무장소 및 업무내용)')+
          p('① 근무장소 : 가상교육센터 및 그 부속시설')+
          p('② 업무내용 : (교육) 업무 및 관련 지원 업무')+
          p('제3조 (근로시간 및 휴게시간)')+
          p('① 근로시간 : 08:00~17:00로 한다.')+p('② 휴게시간 : 11:00~12:00로 한다.')+
          p('제4조 (근로일 및 휴일)')+p('① 근로일 : “별도”의 스케쥴에 따른다.')+
          p('② 휴일 : “별도”의 스케쥴에 따르되, 주휴수당 지급 조건은 별도 확인한다.')+
          p('그 외의 휴일은 취업규칙에 따른다.')+p('제5조 (임금)')+
          p('① 시급 12,384 원(주휴수당 선지급분 포함)으로 한다.')+
          table([['구분','기본시급','주휴수당','계'],['','10,320 원','2,064 원','12,384 원']])+
          p('② 임금은 매주 수요일까지 전주 월요일부터 일요일까지 근무를 기준으로 예금계좌에 지급한다.')+
          p('제6조 (임금 관련 준수 사항)')+p('① 임금 관련 조건은 기재된 문구를 보존한다.')+p('제7조 (기타)'))
    write_docx(path,body)
    result=m3.extract_document_facts('daily_contract',str(path))
    assert_contract(result)
    assert result['status']=='success'
    facts={f['field']:f for f in result['data']['facts']}
    assert facts['contract_period']['value']=='2026-12-01~2027-12-01'
    assert facts['work_hours']['value']=='08:00~17:00' and facts['break_time']['value']=='11:00~12:00'
    assert facts['workplace']['value']=='가상교육센터 및 그 부속시설'
    assert facts['job_description']['value']=='(교육) 업무 및 관련 지원 업무'
    assert facts['working_days']['value']=='“별도”의 스케쥴에 따른다.'
    assert '스케쥴에 따르되' in facts['holidays']['value'] and '그 외의 휴일' in facts['holidays']['value']
    assert facts['hourly_wage']['value']=='12384'
    assert facts['base_hourly_wage']['value']=='10320'
    assert facts['weekly_holiday_allowance']['value']=='2064'
    assert facts['stated_hourly_total']['value']=='12384'
    assert '선지급분 포함' in facts['wage_basis']['value']
    assert '매주 수요일' in facts['payment_schedule']['value']
    assert '전주 월요일부터 일요일까지' in facts['wage_calculation_basis']['value']
    assert facts['wage_conditions']['value']=='① 임금 관련 조건은 기재된 문구를 보존한다.'
    assert all(f['needs_review'] for f in facts.values())
    location=next(l for l in result['data']['source_locations'] if l['page']==facts['base_hourly_wage']['page'])
    assert location['table']==1 and location['row']==2 and result['data']['location_basis']=='docx_block'


@pytest.mark.parametrize('period', ['2026년 2월 30일부터 2027년 12월 1일까지',
                                  '2027년 12월 1일부터 2026년 12월 1일까지',
                                  '년 월 일부터 년 월 일까지'])
def test_invalid_or_blank_korean_contract_period_is_not_invented(period):
    result=m3._result(['근로계약서\n계약기간: '+period],['text'],[])
    assert not any(f['field']=='contract_period' for f in result['data']['facts'])


def test_contract_wage_table_does_not_cross_tables_or_invent_values(tmp_path):
    path=tmp_path/'unmatched-tables.docx'
    write_docx(path,p('근로계약서')+table([['기본시급','주휴수당','계']])+
               table([['10,320 원','2,064 원','12,384 원']]))
    result=m3.extract_document_facts('separate_tables',str(path))
    assert not any(f['field'] in m3.CONTRACT_MONEY_FIELDS for f in result['data']['facts'])


def test_contract_text_fields_use_masked_input_and_keep_existing_values(monkeypatch,caplog):
    text='근로계약서\n근로자 성명: 홍길동\n근무장소: 홍길동 담당 시설\n근로일: 스케쥴에 따른다\n시급 12000원'
    result=m3._result([text],['text'],[])
    assert '홍길동' not in json.dumps(result,ensure_ascii=False)
    assert any(f['field']=='working_days' and f['value']=='스케쥴에 따른다' for f in result['data']['facts'])
    def fail(*args):raise ValueError('PRIVATE contract source')
    monkeypatch.setattr(m3,'_contract_value_facts',fail)
    result=m3._result([text],['text'],[])
    assert result['status']=='error' and any(f['field']=='hourly_wage' for f in result['data']['facts'])
    assert 'PRIVATE' not in json.dumps(result,ensure_ascii=False)+caplog.text


def test_contract_values_through_registered_m1_tool_and_common_model(tmp_path):
    path=tmp_path/'registered-contract.docx'
    write_docx(path,p('근로계약서')+p('근로계약기간')+p('2026년 12월 1일부터 2027년 12월 1일까지')+
               p('근무장소: 가상시설')+p('근로일: 스케쥴에 따른다'))
    registry=load(ROOT/'1_agent_backend/agent/tools.py','daily_m1_registry')
    result=registry.get_registered_tools()['extract_document_facts']('f_registered',str(path))
    assert_contract(result)
    assert result['status']=='success'
    assert {f['field'] for f in result['data']['facts']} >= {'contract_period','workplace','working_days'}


def p(text):
    return f'<w:p><w:r><w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p>'


def table(rows):
    return '<w:tbl>' + ''.join('<w:tr>'+''.join('<w:tc>'+p(cell)+'</w:tc>' for cell in row)+'</w:tr>' for row in rows)+'</w:tbl>'


def write_docx(path, body, extra=None):
    with zipfile.ZipFile(path,'w',compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml',CONTENT_TYPES)
        archive.writestr('_rels/.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        archive.writestr('word/document.xml',f'<w:document xmlns:w="{NS}"><w:body>{body}<w:sectPr/></w:body></w:document>')
        for key,value in (extra or {}).items():
            archive.writestr(key,value)


@pytest.mark.parametrize('title',['근로계약서','급여명세서'])
def test_docx_compound_names_mask_body_table_and_repeated_names(tmp_path,title,caplog,capsys):
    path=tmp_path/'compound-names.docx'
    write_docx(path,p(title)+p('근로자 성명: 홍길동')+
        table([['대표자 성명','김샘플'],['월급','250만원']])+p('홍길동 / 김샘플'))
    result=m3.extract_document_facts('compound_names',str(path))
    assert_contract(result)
    assert result['status']=='success'
    payload=json.dumps(result,ensure_ascii=False)
    captured=capsys.readouterr()
    for name in ('홍길동','김샘플'):
        assert name not in payload+caplog.text+captured.out+captured.err
    assert result['data']['facts'][0]['value']=='2500000'
    assert result['data']['facts'][0]['needs_review']
    assert result['data']['source_format']=='docx'
    assert result['data']['location_basis']=='docx_block'


@pytest.mark.parametrize('label',['기본급','본봉'])
@pytest.mark.parametrize('context,expected_count',[('종전',0),('미지급',1),('과거 미정산',1)])
def test_docx_amount_context_is_consistent_for_standard_and_alias(tmp_path,label,context,expected_count):
    path=tmp_path/'amount-context.docx'
    write_docx(path,p('급여명세서')+table([[context,label,'240만원']]))
    result=m3.extract_document_facts('amount_context',str(path))
    assert_contract(result)
    assert len(result['data']['facts'])==expected_count
    if expected_count:
        assert result['data']['facts'][0]['value']=='2400000'
        assert result['data']['facts'][0]['needs_review']
    else:
        assert result['status']=='empty'


def test_docx_conflicting_amounts_keep_each_table_row(tmp_path):
    path=tmp_path/'conflicting-amounts.docx'
    write_docx(path,p('근로계약서')+table([['기본급','240만원'],['본봉','250만원']]))
    result=m3.extract_document_facts('conflicting_amounts',str(path))
    assert_contract(result)
    facts=result['data']['facts']
    assert {f['value'] for f in facts}=={'2400000','2500000'}
    assert all(f['needs_review'] for f in facts)
    assert len({f['page'] for f in facts})==2
    assert {loc['row'] for loc in result['data']['source_locations'] if loc['kind']=='table_row'}=={1,2}
    assert sum('같은 항목에 여러 값' in w for w in result['data']['warnings'])==1


@pytest.mark.parametrize('special_row',[
    ['연장근로시간','18:00~20:00'],['연장','근로시간','18:00~20:00'],
])
def test_docx_special_hours_do_not_replace_normal_schedule(tmp_path,special_row):
    path=tmp_path/'work-hours-boundaries.docx'
    write_docx(path,p('근로계약서')+table([
        ['소정근로시간','09:00~18:00'],special_row,['휴게시간','12:00~13:00']]))
    result=m3.extract_document_facts('work_hours_boundary',str(path))
    assert_contract(result)
    work=[f for f in result['data']['facts'] if f['field']=='work_hours']
    assert len(work)==1 and work[0]['value']=='09:00~18:00'
    assert work[0]['needs_review']
    assert next(f for f in result['data']['facts'] if f['field']=='break_time')['value']=='12:00~13:00'


def test_docx_paragraph_table_order_masking_and_locations(tmp_path):
    path=tmp_path/'contract.docx'
    write_docx(path,p('근로계약서')+p('성명: 홍길동')+table([
        ['주민번호','900101-1234567'],['전화번호','010-1234-5678'],['월급','2500000원'],
        ['근무시간','09:00~18:00'],['휴게시간','12:00~13:00'],['계좌번호','123456789012']])+p('홍길동'))
    result=m3.extract_document_facts('f',str(path))
    assert_contract(result)
    assert result['status']=='success'
    d=result['data']
    assert d['source_format']=='docx' and d['location_basis']=='docx_block'
    assert d['reader_backend']=='native_docx'
    facts={f['field']:f for f in d['facts']}
    assert facts['monthly_salary']['value']=='2500000'
    location=next(x for x in d['source_locations'] if x['page']==facts['monthly_salary']['page'])
    assert location['kind']=='table_row' and location['row']==3 and location['physical_page'] is None
    payload=json.dumps(result,ensure_ascii=False)
    assert all(s not in payload for s in ['홍길동','900101-1234567','010-1234-5678','123456789012'])
    assert d['privacy_review_required'] is True
    assert all(f['needs_review'] for f in d['facts'])


def test_docx_payslip_and_header_footer(tmp_path):
    path=tmp_path/'payslip.docx'
    write_docx(path,p('급여명세서')+table([['기본급','2500000원'],['실지급액','2300000원']]),
        {'word/header1.xml':f'<w:hdr xmlns:w="{NS}">{p("성명: 홍길동")}</w:hdr>',
         'word/footer1.xml':f'<w:ftr xmlns:w="{NS}">{p("이메일: dummy@example.com")}</w:ftr>'})
    result=m3.extract_document_facts('f',str(path))
    assert result['status']=='success' and result['data']['kind']=='payslip'
    assert {f['field'] for f in result['data']['facts']}=={'base_salary','net_pay'}
    assert any(x['part']=='word/header1.xml' for x in result['data']['source_locations'])
    assert '홍길동' not in json.dumps(result,ensure_ascii=False)


def test_docx_empty_and_unsupported_content_not_silently_complete(tmp_path):
    path=tmp_path/'empty.docx';write_docx(path,'')
    assert m3.extract_document_facts('f',str(path))['status']=='empty'
    write_docx(path,p('근로계약서 월급 2500000원')+'<w:p><w:r><w:drawing/></w:r></w:p>')
    result=m3.extract_document_facts('f',str(path))
    assert result['status']=='error' and result['data']['facts']
    assert result['missing_inputs']
    assert next(i for i in result['data']['contract_review']['items'] if i['field']=='workplace')['status']=='unreadable'


@pytest.mark.parametrize('suffix,fmt',[('.png','PNG'),('.jpg','JPEG'),('.jpeg','JPEG')])
def test_image_common_response_and_ocr_marking(tmp_path,monkeypatch,suffix,fmt):
    path=tmp_path/('scan'+suffix)
    with Image.new('RGB',(300,200),'white') as image:image.save(path,fmt)
    monkeypatch.setattr(m3,'_ocr_module',lambda:SimpleNamespace(recognize_image=lambda path:'근로계약서\n성명: 홍길동\n월급 2500000원'))
    result=m3.extract_document_facts('f',str(path))
    assert_contract(result)
    assert result['status']=='success' and result['data']['source_format']=='image'
    assert result['data']['location_basis']=='image' and result['data']['pages']==1
    assert all(f['extraction_method']=='ocr' and f['needs_review'] for f in result['data']['facts'])
    assert '홍길동' not in json.dumps(result,ensure_ascii=False)


def test_image_ocr_failure_is_safe(tmp_path,monkeypatch,caplog):
    path=tmp_path/'private.png'
    with Image.new('RGB',(10,10)) as image:image.save(path)
    def fail(path):raise RuntimeError('홍길동 private.png')
    monkeypatch.setattr(m3,'_ocr_module',lambda:SimpleNamespace(recognize_image=fail))
    result=m3.extract_document_facts('f',str(path))
    assert result['status']=='error'
    assert '홍길동' not in caplog.text+json.dumps(result,ensure_ascii=False)


@pytest.mark.parametrize('suffix,data',[('.png',b'not image'),('.docx',b'not zip'),('.doc',b'old word')])
def test_bad_format_rejected(tmp_path,suffix,data):
    path=tmp_path/('bad'+suffix);path.write_bytes(data)
    result=m3.extract_document_facts('f',str(path))
    assert_contract(result)
    assert result['status']=='error'


def test_image_mismatch_and_size_limits(tmp_path,monkeypatch):
    path=tmp_path/'fake.jpg'
    with Image.new('RGB',(100,100)) as image:image.save(path,'PNG')
    assert m3.extract_document_facts('f',str(path))['status']=='error'
    path=tmp_path/'big.png'
    with Image.new('RGB',(100,100)) as image:image.save(path)
    monkeypatch.setattr(m3._format_readers(),'MAX_IMAGE_PIXELS',50)
    assert m3.extract_document_facts('f',str(path))['status']=='error'


def test_image_orientation_and_transparency_preprocessing(tmp_path,monkeypatch):
    ocr=load(ROOT/'3_analytics/document_readers.py','test_format_ocr')
    observed=[]
    def recognize(image):
        observed.append((image.size,image.mode,image.getpixel((0,0))))
        return SimpleNamespace(txts=['인식 결과'])
    monkeypatch.setattr(ocr,'_engine',lambda:recognize)
    path=tmp_path/'rotated.jpg'
    with Image.new('RGB',(40,80),'white') as image:
        exif=Image.Exif();exif[274]=6
        image.save(path,exif=exif)
    assert ocr.recognize_image(path)=='인식 결과'
    assert observed[-1][:2]==((80,40),'RGB')
    path=tmp_path/'alpha.png'
    with Image.new('RGBA',(40,80),(0,0,0,0)) as image:image.save(path)
    ocr.recognize_image(path)
    assert observed[-1][2]==(255,255,255)


def test_ocr_coordinates_and_missing_scores_preserve_string_api(tmp_path,monkeypatch):
    readers=load(ROOT/'3_analytics/document_readers.py','test_positions_reader')
    monkeypatch.setattr(readers,'_engine',lambda:lambda image:SimpleNamespace(
        txts=['기본급','2400000원'],boxes=[[[1,2],[81,2],[81,22],[1,22]],
            [[100,2],[200,2],[200,22],[100,22]]],scores=[.97,float('nan')]))
    path=tmp_path/'positions.png'
    with Image.new('RGB',(300,100),'white') as image:image.save(path)
    text=readers.recognize_image(path)
    assert isinstance(text,str) and text=='기본급\n2400000원'
    assert text.image_size==[300,100]
    assert text.ocr_tokens[0]['confidence']==.97
    assert text.ocr_tokens[1]['confidence'] is None


def test_docx_container_limits_and_entities(tmp_path,monkeypatch):
    path=tmp_path/'bad.docx';write_docx(path,p('근로계약서'))
    readers=m3._format_readers()
    with monkeypatch.context() as patch:
        patch.setattr(readers,'MAX_ZIP_BYTES',10)
        assert m3.extract_document_facts('f',str(path))['status']=='error'
    write_docx(path,p('근로계약서'),{'word/vbaProject.bin':b'macro'})
    assert m3.extract_document_facts('f',str(path))['status']=='error'
    malicious='<!DOCTYPE x [<!ENTITY secret "private">]><w:document xmlns:w="'+NS+'"><w:body/></w:document>'
    write_docx(path,'')
    # 별도 정상 ZIP에 DTD 포함 본문을 넣어 XML 단계의 거부 여부를 확인한다.
    with zipfile.ZipFile(path,'w') as z:
        z.writestr('[Content_Types].xml',CONTENT_TYPES)
        z.writestr('word/document.xml',malicious.encode('utf-16'))
    assert m3.extract_document_facts('f',str(path))['status']=='error'


@pytest.mark.skipif(os.getenv('RUN_OCR_INTEGRATION')!='1',reason='실제 OCR 모델 필요')
@pytest.mark.parametrize('suffix,fmt',[('.png','PNG'),('.jpg','JPEG')])
def test_real_image_ocr(tmp_path,suffix,fmt):
    path=tmp_path/('scan'+suffix)
    with Image.new('RGB',(1600,700),'white') as image:
        draw=ImageDraw.Draw(image);font=ImageFont.truetype('C:/Windows/Fonts/malgun.ttf',60)
        for y,text in [(70,'근로계약서'),(220,'성명: 홍길동'),(370,'월급 2500000원')]:draw.text((70,y),text,font=font,fill='black')
        image.save(path,fmt)
    result=m3.extract_document_facts('f',str(path))
    assert result['status']=='success'
    assert any(f['field']=='monthly_salary' and f['value']=='2500000' for f in result['data']['facts'])
    assert '홍길동' not in json.dumps(result,ensure_ascii=False)
