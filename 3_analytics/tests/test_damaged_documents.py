"""훼손 표의 연결 좌표·원문 라벨 보존과 제한적 후보 연결을 검증한다."""
from copy import deepcopy
import math


from test_extract import m3, _ocr_token


def test_layout_deskew_links_a_slanted_row_without_changing_source():
    angle=math.radians(2);cosine,sine=math.cos(angle),math.sin(angle)
    tokens=[_ocr_token(0,'지급총액',10,100,100),_ocr_token(1,'2500000원',1000,100,150)]
    tokens += [_ocr_token(i,'확인용긴항목명',10,200+i*60,150) for i in range(2,8)]
    for token in tokens:token['box']=[[cosine*x-sine*y,sine*x+cosine*y] for x,y in token['box']]
    source=[{'page':1,'ocr_tokens':tokens}];before=deepcopy(source)
    assert not m3._same_row(tokens[0],tokens[1])
    linked=m3._deskew_layout_locations(source)
    assert m3._same_row(linked[0]['ocr_tokens'][0],linked[0]['ocr_tokens'][1])
    assert source==before and linked[0]['ocr_tokens'][0]['box']==before[0]['ocr_tokens'][0]['box']


def test_label_repair_keeps_original_evidence_and_numeric_tokens():
    source=[{'page':1,'ocr_tokens':[_ocr_token(0,'결정(차인)지금액',10,80,170),
                                   _ocr_token(1,'2500000원',230,80,140)]}]
    before=deepcopy(source);normalized=m3._normalize_ocr_labels(source)
    assert m3._ocr_label(normalized[0]['ocr_tokens'][0])=='결정(차인)지급액'
    assert normalized[0]['ocr_tokens'][0]['text']=='결정(차인)지금액' and source==before
    result=m3._result(['급여명세서'],['ocr'],[],source_locations=source)
    fact=next(f for f in result['data']['facts'] if f['field']=='net_pay')
    assert fact['value']=='2500000' and fact['needs_review']
    assert '지금액' in fact['raw_text']


def test_label_repair_never_changes_numbers_or_short_ambiguous_labels():
    tokens=[_ocr_token(0,'장의비(100일분)',10,80,170),_ocr_token(1,'지급공역',10,140),
            _ocr_token(2,'2,500,00O',230,80,140)]
    result=m3._normalize_ocr_labels([{'page':1,'ocr_tokens':tokens}])
    assert not any('_recognized_label' in t for t in result[0]['ocr_tokens'])


def test_parallel_date_cells_do_not_follow_flattened_text_order():
    tokens=[_ocr_token(0,'재해발생일',10,80,120),_ocr_token(1,'사망일자',500,80),
            _ocr_token(2,'2026-12-09',180,80,150),_ocr_token(3,'2026-12-10',650,80,150)]
    # 텍스트 순서상 사망일 뒤에 재해일이 나오더라도 실제 열을 사용한다.
    text='산재보험 유족급여 명세서\n'+'\n'.join(t['text'] for t in tokens)
    result=m3._result([text],['ocr'],[],source_locations=[{'page':1,'ocr_tokens':tokens}])
    dates=result['data']['statement_details']['dates']
    assert [d['value'] for d in dates['accident_date']]==['2026-12-09']
    assert [d['value'] for d in dates['death_date']]==['2026-12-10']


def test_reordered_employee_identifier_is_masked_without_label_adjacency():
    text='산재보험 명세서\n사번\n재무팀\nEMP-2025533\n재해발생일 2026-12-09'
    result=m3._result([text],['ocr'],[])
    assert 'EMP-2025533' not in str(result) and '[사원번호]' in '\n'.join(m3._mask_pages([text]))


def test_unreadable_neighbor_date_label_still_separates_cells():
    tokens=[_ocr_token(0,'휴가시작일',10,80,120),_ocr_token(1,'휴가중료일',500,80,120),
            _ocr_token(2,'2026-12-09',180,80,150),_ocr_token(3,'2026-12-10',650,80,150)]
    result=m3._result(['출산전후휴가 명세서'],['ocr'],[],source_locations=[{'page':1,'ocr_tokens':tokens}])
    dates=result['data']['statement_details']['dates']
    assert dates['leave_start'][0]['value']=='2026-12-09'
    assert 'leave_end' not in dates  # 다른 헤더의 의미는 만들어내지 않는다.
