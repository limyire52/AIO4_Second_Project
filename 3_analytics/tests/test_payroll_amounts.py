"""금액 표기와 표 셀 연결의 오연결·미추출 회귀 검증."""
import pytest

from test_extract import m3, _ocr_token, assert_contract


@pytest.mark.parametrize('amount,value',[
    ('₩2,500,000','2500000'),('￦2,500,000원','2500000'),
    ('W2,500,000','2500000'),('#2,500,000','2500000'),
    ('2.500.000원','2500000'),('2,500,000.00원','2500000.00'),
    ('250만원','2500000'),('10320.50원','10320.50'),
])
def test_currency_and_unambiguous_grouping(amount,value):
    result=m3._result(['급여명세서\n기본급 '+amount],['text'],[])
    assert_contract(result)
    assert result['data']['facts'][0]['value']==value


def test_single_separator_is_not_silently_scaled():
    result=m3._result(['급여명세서\n시급 29.760원'],['text'],[])
    fact=result['data']['facts'][0]
    assert fact['value']=='29.760' and fact['needs_review']
    assert any('구분점' in warning for warning in result['data']['warnings'])


def summary_tokens():
    return [_ocr_token(0,'지급총액',10,80),_ocr_token(1,'공제총액',310,80),
            _ocr_token(2,'결정(차인)지급액',610,80,180),
            _ocr_token(3,'#8,446,920',10,115,150),
            _ocr_token(4,'#1,493,970',310,115,150),
            _ocr_token(5,'#6,952,950',610,115,150)]


def test_summary_columns_do_not_assign_gross_to_net():
    tokens=summary_tokens()
    text='급여명세서\n'+'\n'.join(t['text'] for t in tokens)
    result=m3._result([text],['ocr'],[],source_locations=[{'page':1,'ocr_tokens':tokens}])
    assert_contract(result)
    assert {f['field']:f['value'] for f in result['data']['facts']}=={
        'gross_pay':'8446920','deductions':'1493970','net_pay':'6952950'}
    assert all(f['needs_review'] for f in result['data']['facts'])
    links=result['data']['source_locations'][0]['table_links']
    assert {(l['field'],l['value_token_id']) for l in links}=={
        ('gross_pay',3),('deductions',4),('net_pay',5)}
    assert all(l['connection_basis']=='same_column_below' for l in links)
    assert all('text' not in t for t in result['data']['source_locations'][0]['ocr_tokens'])


def test_flattened_summary_without_coordinates_abstains():
    text='급여명세서\n'+'\n'.join(t['text'] for t in summary_tokens())
    assert not m3._result([text],['text'],[])['data']['facts']


def test_unitless_summary_values_require_label_coordinates():
    tokens=summary_tokens()
    for token in tokens[3:]:token['text']=token['text'][1:]
    result=m3._result(['급여명세서\n'+'\n'.join(t['text'] for t in tokens)],['ocr'],[],
                      source_locations=[{'page':1,'ocr_tokens':tokens}])
    assert {f['field']:f['value'] for f in result['data']['facts']}=={
        'gross_pay':'8446920','deductions':'1493970','net_pay':'6952950'}
    assert all(f['needs_review'] for f in result['data']['facts'])


def test_vertical_connection_does_not_cross_intervening_text():
    tokens=[_ocr_token(0,'실지급액',10,80),_ocr_token(1,'계좌번호',10,105),
            _ocr_token(2,'₩2500000',10,135,140)]
    result=m3._result(['급여명세서\n메모'],['ocr'],[],source_locations=[{'page':1,'ocr_tokens':tokens}])
    assert not result['data']['facts']


def test_multiple_vertical_values_are_not_arbitrarily_selected():
    tokens=[_ocr_token(0,'실지급액',10,80),_ocr_token(1,'₩2500000',10,105,140),
            _ocr_token(2,'₩2600000',10,105,140)]
    result=m3._result(['급여명세서\n메모'],['ocr'],[],source_locations=[{'page':1,'ocr_tokens':tokens}])
    assert not result['data']['facts']
    assert result['data']['source_locations'][0]['table_links'][0]['status']=='needs_review'


def test_bare_identifier_is_not_currency():
    assert not m3._result(['급여명세서\n기본급 2500000'],['text'],[])['data']['facts']
