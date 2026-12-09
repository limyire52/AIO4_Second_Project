"""다양한 명세서의 기간·분류·부호와 위치 기반 개인정보 보호 회귀 검증."""
import pytest
from test_extract import m3, _ocr_token


@pytest.mark.parametrize('category',m3.STATEMENT_CATEGORIES)
def test_explicit_category_column_supports_statement_items(category):
    tokens=[_ocr_token(0,'구분',10,20),_ocr_token(1,'항목명',140,20),_ocr_token(2,'금액',320,20),
            _ocr_token(3,category,10,80),_ocr_token(4,'시험항목',140,80),_ocr_token(5,'10000',320,80)]
    detail=m3._result(['자격수당 지급 명세서'],['ocr'],[],source_locations=[{'page':1,'ocr_tokens':tokens}])['data']['statement_details']
    assert [(i['category'],i['name'],i['amount']) for i in detail['line_items']]==[(category,'시험항목','10000')]


@pytest.mark.parametrize('label,key',[
    ('퇴사일','retire_date'),('출장시작일','trip_start'),('출장종료일','trip_end'),
    ('휴업시작일','shutdown_start'),('휴업종료일','shutdown_end'),('해고일자','dismissal_date'),
    ('휴가시작일','leave_start'),('휴가종료일','leave_end'),('재해발생일','accident_date'),
    ('요양시작일','care_start'),('요양종료일','care_end'),('치유(판정)일','cure_date'),('사망일자','death_date'),
])
def test_statement_date_labels(label,key):
    detail=m3._result(['산재보험 명세서\n'+label+':2026-12-09'],['text'],[])['data']['statement_details']
    assert detail['dates'][key][0]['value']=='2026-12-09'


@pytest.mark.parametrize('amount',['-100,000원','₩-100,000','−100,000원'])
def test_negative_adjustment_is_preserved_and_requires_review(amount):
    result=m3._result(['급여명세서\n실지급액 '+amount],['text'],[])
    fact=result['data']['facts'][0]
    assert fact['value']=='-100000' and fact['needs_review']


def test_negative_unitless_adjustment_in_category_column():
    tokens=[_ocr_token(0,'조정',10,80),_ocr_token(1,'월상한조정',140,80),_ocr_token(2,'-100,000',320,80)]
    detail=m3._result(['자격수당 지급 명세서'],['ocr'],[],source_locations=[{'page':1,'ocr_tokens':tokens}])['data']['statement_details']
    assert detail['line_items'][0]['amount']=='-100000'


def test_identifier_zero_is_masked_but_unrelated_zero_is_retained():
    tokens=[_ocr_token(0,'사번',10,20),_ocr_token(1,'0',140,20),_ocr_token(2,'공제',10,80),
            _ocr_token(3,'소득세',140,80),_ocr_token(4,'0',320,80)]
    text='급여명세서\n'+'\n'.join(t['text'] for t in tokens)
    safe,_=m3._safe_spatial_locations([text],[{'page':1,'ocr_tokens':tokens}])
    assert safe[0]['ocr_tokens'][1]['text']==''
    assert safe[0]['ocr_tokens'][4]['text']=='0'
    result=m3._result([text],['ocr'],[],source_locations=[{'page':1,'ocr_tokens':tokens}])
    assert result['data']['statement_details']['line_items'][0]['amount']=='0'
    assert all('text' not in t for t in result['data']['source_locations'][0]['ocr_tokens'])


def test_category_ocr_repair_requires_category_header_alignment():
    tokens=[_ocr_token(0,'구분',10,20),_ocr_token(1,'z급',10,80),
            _ocr_token(2,'미사용연차수당',140,80),_ocr_token(3,'10000',380,80)]
    assert m3._statement_category(tokens[1],tokens)=='지급'
    assert m3._statement_category(tokens[1],tokens[1:]) is None


def test_amount_column_excludes_numeric_note_column():
    tokens=[_ocr_token(0,'구분',10,20),_ocr_token(1,'금액',320,20),_ocr_token(2,'비고',580,20),
            _ocr_token(3,'여비',10,80),_ocr_token(4,'교통비',140,80),_ocr_token(5,'15000',320,80),
            _ocr_token(6,'10',580,80)]
    items=m3._result(['출장여비 정산 명세서'],['ocr'],[],source_locations=[{'page':1,'ocr_tokens':tokens}])['data']['statement_details']['line_items']
    assert len(items)==1 and items[0]['amount']=='15000'


def test_title_precedes_allowances_mentioned_in_body():
    detail=m3._result(['퇴직금 산정 명세서\n연차수당(3/12 반영) 10000원'],['text'],[])['data']['statement_details']
    assert detail['document_type']=='severance'


def test_structured_results_are_not_reported_empty():
    result=m3._result(['출장여비 정산 명세서\n출장시작일 2026-12-09'],['text'],[])
    assert result['status']=='success' and not result['data']['facts']
