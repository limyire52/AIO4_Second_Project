"""문서 종류·날짜·항목·산술 점검의 구분 및 개인정보 보존 검증."""
import json
import pytest
from test_extract import m3, _ocr_token, load, ROOT


@pytest.mark.parametrize('title,kind',[
    ('급여명세서','payroll'),('연차미사용수당 명세서','annual_leave'),
    ('자격수당 지급 명세서','license'),('출장여비 정산 명세서','travel'),
    ('퇴직금 산정 명세서','severance'),('연장·야간·휴일 가산수당 계산서','overtime_detail'),
    ('휴업수당 산정 명세서','shutdown_allowance'),('해고예고수당 산정 명세서','dismissal_notice_pay'),
    ('출산전후휴가 명세서','maternity_parental'),('산재보험 휴업급여 명세서','industrial_accident'),
    ('산재보험 장해급여 명세서','ind_acc_disability'),('산재보험 유족급여 명세서','ind_acc_survivor'),
])
def test_statement_type_is_additive_and_specific(title,kind):
    result=m3._result([title],['text'],[])
    assert result['data']['statement_details']['document_type']==kind
    assert result['data']['kind'] in ('contract','payslip','unknown')


def test_payment_date_issue_date_and_period_are_distinct():
    text='급여명세서\n지급일 2026-12-25\n발행일자 2026-12-20\n귀속연월 2026-11'
    dates=m3._result([text],['text'],[])['data']['statement_details']['dates']
    assert {k:v[0]['value'] for k,v in dates.items()}=={
        'payment_date':'2026-12-25','issue_date':'2026-12-20','pay_period':'2026-11'}
    assert not m3._result(['급여명세서\n지급일 2026-02-30'],['text'],[])['data']['statement_details']['dates']


def test_date_header_below_and_tax_items_preserve_masking():
    tokens=[_ocr_token(0,'지급(결정)일',10,30,130),_ocr_token(1,'2026-12-25',10,65,130),
            _ocr_token(2,'공제',10,120),_ocr_token(3,'지방소득세',130,120),
            _ocr_token(4,'10,000',300,120),_ocr_token(5,'홍길동',10,180)]
    result=m3._result(['급여명세서\n성명: 홍길동'],['ocr'],[],source_locations=[{'page':1,'ocr_tokens':tokens}])
    detail=result['data']['statement_details']
    assert detail['dates']['payment_date'][0]['value']=='2026-12-25'
    assert [(i['name'],i['amount'],i['category']) for i in detail['line_items']]==[('지방소득세','10000','공제')]
    assert '홍길동' not in json.dumps(result,ensure_ascii=False)


def test_native_income_tax_does_not_consume_local_income_tax():
    detail=m3._result(['급여명세서\n소득세:100000원\n지방소득세:10000원'],['text'],[])['data']['statement_details']
    assert {(i['name'],i['amount']) for i in detail['line_items']}=={('소득세','100000'),('지방소득세','10000')}


def test_arithmetic_checks_do_not_claim_missing_items_are_errors():
    checker=load(ROOT/'3_analytics/document_check.py','statement_arithmetic')
    amounts={k:[{'value':v}] for k,v in {'gross_pay':'300','total_deduction':'50','net_pay':'250'}.items()}
    result=checker.check_statement_arithmetic(amounts,[])
    assert result['status']=='incomplete' and result['detected_error'] is None
    amounts['net_pay']=[{'value':'260'}]
    result=checker.check_statement_arithmetic(amounts,[])
    assert result['status']=='mismatch' and result['detected_error'] is True
    assert result['legal_judgment_performed'] is False
    amounts['gross_pay'].append({'value':'500'})
    assert checker.check_statement_arithmetic(amounts,[])['detected_error'] is None


def test_unknown_deduction_with_explicit_category_is_supported():
    tokens=[_ocr_token(0,'공제',10,80),_ocr_token(1,'조합비',130,80),_ocr_token(2,'20000',300,80)]
    detail=m3._result(['급여명세서'],['ocr'],[],source_locations=[{'page':1,'ocr_tokens':tokens}])['data']['statement_details']
    assert [(i['name'],i['amount']) for i in detail['line_items']]==[('조합비','20000')]


def test_spaced_native_labels_and_nonpayroll_amounts():
    detail=m3._result(['연차미사용수당 명세서\n1일 통상임금: 100000원\n발행 일자: 2026-12-09'],['text'],[])['data']['statement_details']
    assert detail['critical_amounts']['daily_ordinary_wage'][0]['value']=='100000'
    assert detail['dates']['issue_date'][0]['value']=='2026-12-09'


def test_contract_references_to_allowances_do_not_reclassify_the_document():
    detail=m3._result(['근로계약서\n퇴직금과 연차수당은 별도 확인'],['text'],[])['data']['statement_details']
    assert detail['document_type']=='contract'


def test_arithmetic_failure_preserves_core_facts(monkeypatch):
    def fail(*args):raise RuntimeError('PRIVATE FAILURE')
    monkeypatch.setattr(m3._document_checker(),'check_statement_arithmetic',fail)
    result=m3._result(['급여명세서\n기본급 2500000원'],['text'],[])
    assert result['status']=='error' and result['data']['facts'][0]['value']=='2500000'
    assert 'PRIVATE FAILURE' not in json.dumps(result,ensure_ascii=False)


def test_bonus_item_synonyms_preserve_original_names_and_share_canonical_candidate():
    result=m3._result(['급여명세서\n보너스 100000원\n상여 100000원\n상여금 100000원'],['text'],[])
    detail=result['data']['statement_details']
    assert {i['name'] for i in detail['line_items']}=={'보너스','상여','상여금'}
    aliases=[i for i in detail['line_items'] if i['name']!='상여금']
    assert all(i['canonical_name']=='상여금' and i['needs_review'] for i in aliases)
    assert detail['repeat_groups'][0]['name']=='상여금'
    assert all(i['automatic_sum_allowed'] is False for i in detail['line_items'])


@pytest.mark.parametrize('label', ['점심시간','중식시간','식사시간'])
def test_work_log_meal_header_is_candidate_not_confirmed_break(label):
    text=f'근무일지\n날짜 | 출근 | 퇴근 | {label}\n2026-12-01 | 09:00 | 18:00 | 12:00~13:00'
    result=m3._result([text],['text'],[])
    row=result['data']['work_log']['records'][0]
    assert row['breaks'][0]['start']=='12:00'
    assert 'meal_time_requires_confirmation' in row['review_reasons'] and row['needs_review']


def test_work_log_meal_label_and_ocr_header_are_flagged():
    text='근무일지\n2026-12-01 출근 09:00 퇴근 18:00 점심시간 12:00~13:00'
    row=m3._result([text],['text'],[])['data']['work_log']['records'][0]
    assert 'meal_time_requires_confirmation' in row['review_reasons']
    tokens=[_ocr_token(0,'날짜',10,10),_ocr_token(1,'출근',180,10),_ocr_token(2,'퇴근',300,10),
            _ocr_token(3,'점심시간',420,10),_ocr_token(4,'2026-12-01',10,70,130),
            _ocr_token(5,'09:00',180,70),_ocr_token(6,'18:00',300,70),_ocr_token(7,'12:00~13:00',420,70,170)]
    row=m3._result(['근무일지'],['ocr'],[],source_locations=[dict(page=1,ocr_tokens=tokens)])['data']['work_log']['records'][0]
    assert row['breaks'][0]['end']=='13:00' and 'meal_time_requires_confirmation' in row['review_reasons']


def test_contract_review_aliases_are_not_reported_as_confirmed_standard_labels():
    result=m3._result(['근로계약서\n보너스 100000원\n점심시간 12:00~13:00'],['text'],[])
    items={i['field']:i for i in result['data']['contract_review']['items']}
    assert items['bonus']['status']=='needs_review'
    assert items['break_time']['status']=='needs_review'


@pytest.mark.parametrize('method', ['text', 'ocr'])
def test_repeated_statement_rows_preserve_positions_and_block_automatic_sum(method):
    text = ('급여명세서\n근로자 성명: 홍길동\n지급총액 200000원\n공제총액 0원\n실지급액 200000원\n'
            '식대 100000원\n식대 100000원')
    result = m3._result([text], [method], [])
    from test_extract import assert_contract
    assert_contract(result)
    detail = result['data']['statement_details']
    items = detail['line_items']
    assert len(items) == 2 and len({i['occurrence_id'] for i in items}) == 2
    assert items[0]['row'] != items[1]['row']
    assert all(i['needs_review'] and i['possible_repeat'] and i['automatic_sum_allowed'] is False for i in items)
    assert len(detail['repeat_groups']) == 1 and detail['repeat_groups'][0]['count'] == 2
    check = next(c for c in detail['arithmetic']['checks'] if c['check'] == 'item_sum_지급')
    assert check['observed_sum'] is None and check['status'] == 'incomplete'
    assert check['reason'] == 'repeated_item_requires_confirmation'
    assert detail['arithmetic']['detected_error'] is None
    assert any('재기재' in q for q in result['missing_inputs'])
    assert '홍길동' not in json.dumps(result, ensure_ascii=False)


def test_repeated_ocr_items_keep_token_positions_but_not_duplicate_same_observation():
    tokens = [_ocr_token(0, '식대', 10, 50), _ocr_token(1, '100000원', 200, 50),
              _ocr_token(2, '식대', 10, 100), _ocr_token(3, '100000원', 200, 100)]
    positions = [dict(page=1, ocr_tokens=tokens)]
    result = m3._result(['급여명세서'], ['ocr'], [], source_locations=positions)
    items = result['data']['statement_details']['line_items']
    assert len(items) == 2 and [i['token_ids'] for i in items] == [[0, 1], [2, 3]]
    assert all(i['possible_repeat'] for i in items)
    # 동일 좌표 관찰을 처리 경로가 두 번 전달한 경우만 중복 제거한다.
    repeated = m3._statement_items(['급여명세서'], ['ocr'], positions + positions)
    assert len(repeated) == 2


def test_repeated_items_on_different_pages_are_not_collapsed():
    result = m3._result(['급여명세서\n식대 100000원', '급여명세서\n식대 100000원'], ['text', 'text'], [])
    items = result['data']['statement_details']['line_items']
    assert [i['page'] for i in items] == [1, 2]
    assert all(i['possible_repeat'] for i in items)


def test_arithmetic_itself_blocks_unannotated_repeated_items():
    checker = load(ROOT/'3_analytics/document_check.py', 'repeat_arithmetic')
    amounts = {k:[dict(value=v)] for k,v in {'gross_pay':'200000','total_deduction':'0','net_pay':'200000'}.items()}
    items = [dict(name='식대', amount='100000', category='지급'),
             dict(name='식 대', amount='100000.00', category='지급')]
    result = checker.check_statement_arithmetic(amounts, items)
    check = next(c for c in result['checks'] if c['check'] == 'item_sum_지급')
    assert check['observed_sum'] is None and check['automatic_sum_allowed'] is False
    assert result['repeat_review_required'] and result['legal_judgment_performed'] is False


def test_non_repeated_items_keep_existing_arithmetic():
    result = m3._result(['급여명세서\n지급총액 300000원\n공제총액 10000원\n실지급액 290000원\n'
                        '기본급 200000원\n식대 100000원\n소득세 10000원'], ['text'], [])
    detail = result['data']['statement_details']
    assert not detail['repeat_groups']
    assert detail['arithmetic']['status'] == 'consistent'
    assert not detail['arithmetic']['repeat_review_required']


def test_repeated_docx_table_rows_keep_block_locations(tmp_path):
    from test_document_formats import write_docx, p, table
    path = tmp_path/'repeated-payslip.docx'
    write_docx(path, p('급여명세서') + table([['식대', '100000원'], ['식대', '100000원']]))
    result = m3.extract_document_facts('f_repeated_docx', str(path))
    items = result['data']['statement_details']['line_items']
    assert len(items) == 2 and items[0]['page'] != items[1]['page']
    assert all(i['possible_repeat'] for i in items)


def work_result(text, **kwargs):
    result = m3._result([text], ['text'], [], **kwargs)
    from test_extract import assert_contract
    assert_contract(result)
    return result, result['data']['work_log']


def test_work_log_native_rows_keep_dates_order_evidence_and_duplicates():
    text = ('근무일지\n날짜 | 출근 | 퇴근 | 휴게\n'
            '2026-12-01 | 09:00 | 18:00 | 12:00~13:00\n'
            '2026-12-01 | 09:00 | 18:00 | 12:00~13:00\n'
            '2026-12-02 | 10:00 | 19:00 | 13:00~14:00')
    result, log = work_result(text)
    assert result['status'] == 'success' and result['data']['kind'] == 'unknown'
    assert log['applied'] and log['legal_judgment_performed'] is False and log['automatic_calculation'] is False
    rows = log['records']
    assert [r['date'] for r in rows] == ['2026-12-01', '2026-12-01', '2026-12-02']
    assert len({r['row_id'] for r in rows}) == 3
    assert all(r['page'] == 1 and not r['needs_review'] for r in rows)
    assert rows[0]['check_in'] == '09:00' and rows[0]['check_out'] == '18:00'
    assert rows[0]['breaks'][0]['start'] == '12:00'
    assert '2026-12-01' in rows[0]['raw_text']
    assert not any('문서 종류 확인' in q for q in result['missing_inputs'])


@pytest.mark.parametrize('end,offset', [('익일 06:00', 1), ('다음날 06:00', 1), ('06:00', None), ('24:00', 1)])
def test_work_log_overnight_requires_confirmation_without_guessing_next_date(end, offset):
    result, log = work_result(f'근무일지\n2026-12-01 출근 22:00 퇴근 {end} 휴게 23:00~23:15')
    row = log['records'][0]
    assert row['check_out_day_offset'] == offset and row['needs_review']
    assert 'overnight_confirmation' in row['review_reasons']
    assert result['missing_inputs'] and 'overtime_hours' not in row


@pytest.mark.parametrize('line', [
    '2026-12-01 09:00~18:00 휴게 12:00~13:00, 15:00~15:15',
    '2026-12-01 출근 09:00 퇴근 18:00 휴게1 12:00~13:00 휴게2 15:00~15:15',
])
def test_work_log_multiple_breaks_are_preserved_and_flagged(line):
    _, log = work_result('근무일지\n' + line)
    row = log['records'][0]
    assert row['check_in'] == '09:00' and row['check_out'] == '18:00'
    assert [(b['start'], b['end']) for b in row['breaks']] == [('12:00', '13:00'), ('15:00', '15:15')]
    assert 'multiple_breaks_confirmation' in row['review_reasons']


def test_work_log_missing_checkout_does_not_shift_break_or_note_into_checkout():
    text = ('근태기록\n일자 | 출근 | 퇴근 | 휴게 | 비고\n'
            '2026-12-01 | 09:00 | | 12:00~13:00 | 연락 18:00')
    result, log = work_result(text)
    row = log['records'][0]
    assert row['check_out'] is None and row['check_in'] == '09:00'
    assert 'missing_check_out' in row['review_reasons']
    assert row['breaks'][0]['start'] == '12:00' and result['status'] == 'success'


@pytest.mark.parametrize('line,issue', [
    ('2026-02-30 출근 09:00 퇴근 18:00 휴게 없음', 'invalid_date'),
    ('12/01 출근 09:00 퇴근 18:00 휴게 없음', 'date_requires_year'),
    ('2026-12-01 출근 09:00 퇴근 25:00 휴게 없음', 'invalid_check_out'),
    ('2026-12-01 출근 09:00 퇴근 09:00 휴게 없음', 'equal_clock_times'),
    ('2026-12-01 출근 09:00 퇴근 18:00 휴게 60분', 'unparsed_break_text'),
])
def test_work_log_unresolved_values_are_not_invented(line, issue):
    _, log = work_result('근무일지\n' + line)
    assert issue in log['records'][0]['review_reasons']
    assert log['records'][0]['needs_review']


def test_work_log_month_day_uses_only_unique_explicit_year():
    _, log = work_result('2026년 근무일지\n12/01 출근 09:00 퇴근 18:00 휴게 없음')
    assert log['records'][0]['date'] == '2026-12-01'
    _, log = work_result('2025년 및 2026년 근무일지\n12/01 출근 09:00 퇴근 18:00 휴게 없음')
    assert log['records'][0]['date'] is None


def test_work_log_ocr_uses_coordinates_instead_of_flattened_order_and_masks_names():
    tokens = [_ocr_token(0, '일자', 10, 10), _ocr_token(1, '출근', 180, 10),
              _ocr_token(2, '퇴근', 300, 10), _ocr_token(3, '휴게', 420, 10),
              _ocr_token(4, '비고', 650, 10), _ocr_token(5, '2026-12-01', 10, 70, 130),
              _ocr_token(6, '09:00', 180, 70), _ocr_token(7, '12:00~13:00', 420, 70, 180),
              _ocr_token(8, '18:00', 650, 70), _ocr_token(9, '홍길동', 760, 70)]
    original = json.loads(json.dumps(tokens))
    result = m3._result(['근무일지\n근로자 성명: 홍길동\n18:00\n12:00~13:00\n09:00\n2026-12-01'],
                        ['ocr'], [], source_locations=[dict(page=1, ocr_tokens=tokens)])
    row = result['data']['work_log']['records'][0]
    assert row['check_in'] == '09:00' and row['check_out'] is None
    assert 'missing_check_out' in row['review_reasons'] and 'ocr_verification_required' in row['review_reasons']
    assert row['breaks'][0]['end'] == '13:00' and row['token_ids']
    assert '홍길동' not in json.dumps(result, ensure_ascii=False)
    assert tokens == original


def test_work_log_preserves_existing_facts_and_does_not_parse_contract_as_attendance():
    result, log = work_result('근로계약서\n월급 2500000원\n근무시간 09:00~18:00\n2026-12-01 계약 체결')
    assert not log['applied'] and not log['records']
    assert {f['field'] for f in result['data']['facts']} == {'monthly_salary', 'work_hours'}


def test_work_log_docx_table_keeps_block_and_row_location(tmp_path):
    from test_document_formats import write_docx, p, table
    path = tmp_path / 'work-log.docx'
    write_docx(path, p('근무일지') + table([['날짜', '출근', '퇴근', '휴게1', '휴게2'],
               ['2026-12-01', '09:00', '18:00', '12:00~13:00', '15:00~15:15']]))
    result = m3.extract_document_facts('f_work_docx', str(path))
    row = result['data']['work_log']['records'][0]
    assert row['location_basis'] == 'docx_block' and row['page'] == 3
    assert row['source_location']['table'] == 1 and row['source_location']['row'] == 2
    assert len(row['breaks']) == 2 and row['needs_review']


@pytest.mark.parametrize('text', [
    '근무일지\n2026-12-01 | 09:00 | 18:00 | 12:00~13:00',
    '근무일지\n날짜 | 출근 | 퇴근 | 휴게\n2026-12-01 | 09:00 | 12:00~13:00',
    '근무일지\n2026-12-01 09:00 18:00 12:00~13:00',
])
def test_work_log_ambiguous_columns_do_not_turn_break_into_work_interval(text):
    _, log = work_result(text)
    row = log['records'][0]
    assert row['check_in'] is None and row['check_out'] is None and row['needs_review']


def test_work_log_failure_preserves_existing_facts_and_hides_exception(monkeypatch, caplog):
    def fail(*args):
        raise ValueError('홍길동 private-work-log.pdf')
    monkeypatch.setattr(m3, '_work_log', fail)
    result = m3._result(['근로계약서\n월급 2500000원'], ['text'], [])
    assert result['status'] == 'error' and result['data']['facts'][0]['value'] == '2500000'
    assert '홍길동' not in json.dumps(result, ensure_ascii=False) + caplog.text


def test_work_log_cli_reads_docx_through_real_basic_worker(tmp_path):
    import subprocess
    import sys
    from test_document_formats import write_docx, p, table
    path = tmp_path / 'work-log.docx'
    write_docx(path, p('근무일지') + table([['날짜', '출근', '퇴근', '휴게'],
               ['2026-12-01', '22:00', '익일 06:00', '23:00~23:15']]))
    completed = subprocess.run([sys.executable, '-X', 'utf8', '-B', str(ROOT/'3_analytics/extract.py'), str(path)],
                               capture_output=True, text=True, encoding='utf-8', timeout=30)
    result = json.loads(completed.stdout)
    assert completed.returncode == 0 and result['status'] == 'success'
    row = result['data']['work_log']['records'][0]
    assert row['check_in'] == '22:00' and row['check_out'] == '06:00'
    assert row['check_out_day_offset'] == 1 and row['needs_review']
    assert not completed.stderr.strip()


@pytest.mark.parametrize('title', ['근로계약서', '급여명세서'])
def test_work_log_reference_in_other_document_is_not_a_work_log(title):
    _, log = work_result(title + '\n근무일지 참고\n2026-12-01 출근 09:00 퇴근 18:00 휴게 없음')
    assert not log['applied'] and not log['records']


def test_work_log_break_columns_in_ocr_keep_both_intervals():
    tokens = [_ocr_token(0, '날짜', 10, 10), _ocr_token(1, '출근', 180, 10),
              _ocr_token(2, '퇴근', 300, 10), _ocr_token(3, '휴게1', 420, 10),
              _ocr_token(4, '휴게2', 650, 10), _ocr_token(5, '2026-12-01', 10, 70, 130),
              _ocr_token(6, '09:00', 180, 70), _ocr_token(7, '18:00', 300, 70),
              _ocr_token(8, '12:00~13:00', 420, 70, 170), _ocr_token(9, '15:00~15:15', 650, 70, 170)]
    result = m3._result(['근무일지'], ['ocr'], [], source_locations=[dict(page=1, ocr_tokens=tokens)])
    row = result['data']['work_log']['records'][0]
    assert len(row['breaks']) == 2 and row['check_out'] == '18:00'
    assert 'multiple_breaks_confirmation' in row['review_reasons']
