"""Local fixtures: people selection, Excel parsing and independent wage checks."""
from copy import deepcopy
from decimal import Decimal as D
from importlib import import_module
import json
from pathlib import Path
from xml.sax.saxutils import escape
import zipfile

import pytest

office = import_module('3_analytics.office_readers')
roster = import_module('3_analytics.roster_payroll')


def workbook(path, rows, formula=None):
    def col(index):
        result = ''
        while index:
            index, digit = divmod(index-1, 26)
            result = chr(65+digit)+result
        return result
    body = []
    for r, values in enumerate(rows, 1):
        cells = []
        for c, value in enumerate(values, 1):
            ref = f'{col(c)}{r}'
            if formula == ref:
                cells.append(f'<c r="{ref}"><f>1+1</f><v>2</v></c>')
            else:
                cells.append(f'<c r="{ref}" t="inlineStr"><is><t>{escape(str(value))}</t></is></c>')
        body.append(f'<row r="{r}">{"".join(cells)}</row>')
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('xl/workbook.xml', '<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships"><sheets><sheet name="근무표" sheetId="1" r:id="rId1"/></sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels', '<Relationships><Relationship Id="rId1" Target="worksheets/sheet1.xml"/></Relationships>')
        z.writestr('xl/worksheets/sheet1.xml', '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData>'+''.join(body)+'</sheetData></worksheet>')


def settings(**changes):
    result = dict(hourly_wage='12000', inputs_confirmed=True, premium_applies=True,
                  holidays_confirmed=True, paid_hours_confirmed=True)
    result.update(changes)
    return result


def test_horizontal_selects_only_one_worker_and_never_returns_names(tmp_path):
    path = tmp_path/'roster.xlsx'
    workbook(path, [['2026년 12월 근무표'], ['이름', '12/14', '12/15'],
                    ['가상가', '09:00-18:00 (휴게 12:00-13:00)', '휴무'],
                    ['가상나', '09:00-21:00 (휴게 12:00-13:00)', '09:00-18:00 (휴게 12:00-13:00)']])
    result = roster.calculate_roster(path, '가상가의 임금을 계산해 주세요', settings())
    assert result['status'] == 'success'
    assert result['data']['expected_amount'] == int(D('12000')*D(8))
    assert result['data']['minutes']['work'] == 480
    assert not result['data']['external_llm_used']
    assert all(name not in json.dumps(result, ensure_ascii=False) for name in ['가상가', '가상나'])
    texts, _, _, locations, _ = office.read_xlsx(path)
    assert '가상가' not in str((texts, locations)) and '가상나' not in str((texts, locations))


def test_vertical_and_fractional_hours(tmp_path):
    path = tmp_path/'v.xlsx'
    workbook(path, [['이름', '날짜', '출근', '퇴근', '휴게'],
                    ['가상가', '2026-12-14', '09:00', '18:30', '12:00-13:00']])
    result = roster.calculate_roster(path, '', settings(worker_name='가상가'))
    assert result['status'] == 'success'
    assert result['data']['expected_amount'] == 105000  # 8.5*12000 + .5*12000*.5


def test_weekly_daily_overtime_not_double_counted():
    options = roster.Options.model_validate(settings())
    records = [dict(date=f'2026-12-{14+i}', work_minutes=600, night_minutes=0) for i in range(5)]
    result = roster._amounts(records, D(12000), options)
    assert result['minutes']['overtime'] == 600
    assert result['expected_amount'] == 660000
    records = [dict(date=f'2026-12-{14+i}', work_minutes=420, night_minutes=0) for i in range(6)]
    assert roster._amounts(records, D(12000), options)['minutes']['overtime'] == 120


def test_holiday_night_and_explicit_paid_entitlements():
    options = roster.Options.model_validate(settings(holiday_dates=['2026-12-25'],
                    weekly_paid_hours={'2026-12-21': '8'}, other_paid_hours='8'))
    records = [roster._shift('14:00-00:00 (휴게 18:00-19:00)', '2026-12-25', {}, True)]
    result = roster._amounts(records, D(12000), options)
    # worked 9h: 108000 + holiday (8*.5+1)*12000 + night 2*.5*12000 + paid 16*12000
    assert result['expected_amount'] == 372000
    assert result['components']['overtime'] == '0.0' or D(result['components']['overtime']) == 0


def test_overnight_break_excluded_from_night():
    record = roster._shift('18:00-04:00 (휴게 00:00-01:00)', '2026-12-21', {}, True)
    assert record['work_minutes'] == 540 and record['night_minutes'] == 300


@pytest.mark.parametrize('text', ['', '09:00-18:00', '09:00-18:00 (휴게 20:00-21:00)',
    '09:00-18:00 (휴게 12:00-13:00, 12:30-13:30)', '09:00-09:00 (휴게 없음)',
    '09:00-24:30 (휴게 없음)', '연차', '09:00-18:00 (휴게 60분)',
    '09:00-18:00 19:00-20:00', '18:00-04:00 (휴게 00:00-01:00)'])
def test_ambiguous_shift_is_not_silently_calculated(text):
    with pytest.raises(ValueError):
        roster._shift(text, '2026-12-21', {}, False)


@pytest.mark.parametrize('change', [dict(hourly_wage=''), dict(inputs_confirmed=False),
    dict(premium_applies=None), dict(holidays_confirmed=False), dict(paid_hours_confirmed=False)])
def test_missing_confirmations_do_not_produce_amount(tmp_path, change):
    path = tmp_path/'r.xlsx'
    workbook(path, [['이름', '날짜', '출근', '퇴근', '휴게'], ['가상가', '2026-12-14', '09:00', '18:00', '12:00-13:00']])
    result = roster.calculate_roster(path, '가상가', settings(**change))
    assert result['status'] == 'missing_input' and 'expected_amount' not in result['data']


@pytest.mark.parametrize('formula', ['A2', 'B2', 'C2', 'D2', 'E2'])
def test_formula_target_cells_never_used(tmp_path, formula):
    path = tmp_path/'r.xlsx'
    workbook(path, [['이름', '날짜', '출근', '퇴근', '휴게'], ['가상가', '2026-12-14', '09:00', '18:00', '12:00-13:00']], formula)
    result = roster.calculate_roster(path, '가상가', settings())
    assert result['status'] != 'success' and 'expected_amount' not in result['data']


def test_duplicate_day_and_multiple_people_block_total(tmp_path):
    path = tmp_path/'r.xlsx'
    rows = [['이름', '날짜', '출근', '퇴근', '휴게'], ['가상가', '2026-12-14', '09:00', '18:00', '12:00-13:00']]
    workbook(path, rows+[rows[1]])
    assert roster.calculate_roster(path, '가상가', settings())['status'] == 'missing_input'
    workbook(path, rows+[['가상나', '2026-12-15', '09:00', '18:00', '12:00-13:00']])
    assert roster.calculate_roster(path, '가상가와 가상나', settings())['status'] == 'missing_input'
    assert roster.calculate_roster(path, '가상나', settings(worker_name='가상가'))['status'] == 'missing_input'


def test_hwpx_paragraph_and_table(tmp_path):
    path = tmp_path/'contract.hwpx'
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('mimetype', 'application/hwp+zip')
        z.writestr('Contents/section0.xml', '<sec xmlns:hp="urn:hp"><hp:p><hp:run><hp:t>근로계약서 월급 2500000원</hp:t></hp:run></hp:p><hp:p><hp:run><hp:tbl><hp:tr><hp:tc><hp:p><hp:run><hp:t>기본급</hp:t></hp:run></hp:p></hp:tc><hp:tc><hp:p><hp:run><hp:t>2400000원</hp:t></hp:run></hp:p></hp:tc></hp:tr></hp:tbl></hp:run></hp:p></sec>')
    texts, _, failures, locations, _ = office.read_hwpx(path)
    assert not failures and texts == ['근로계약서 월급 2500000원', '기본급 : 2400000원']
    assert locations[1]['kind'] == 'table_row'


def test_xml_entities_and_zip_traversal_rejected(tmp_path):
    path = tmp_path/'bad.hwpx'
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('mimetype', 'application/hwp+zip')
        z.writestr('Contents/section0.xml', '<!DOCTYPE x [<!ENTITY x "secret">]><x>&x;</x>')
    with pytest.raises(ValueError): office.read_hwpx(path)
    with zipfile.ZipFile(path, 'w') as z: z.writestr('../outside', 'x')
    with pytest.raises(ValueError): office.archive(path)


def test_native_excel_dates_and_times_keep_types(tmp_path):
    path = tmp_path/'typed.xlsx'
    workbook(path, [['이름', '날짜', '출근', '퇴근', '휴게'], ['가상가', '', '', '', '12:00-13:00']])
    with zipfile.ZipFile(path) as z:
        parts = {name: z.read(name) for name in z.namelist()}
    body = parts['xl/worksheets/sheet1.xml'].decode()
    import re
    for ref, style, value in [('B2', 1, '46370'), ('C2', 2, '0.375'), ('D2', 2, '0.75')]:
        body = re.sub(r'<c r="'+ref+r'".*?</c>', f'<c r="{ref}" s="{style}"><v>{value}</v></c>', body)
    parts['xl/worksheets/sheet1.xml'] = body.encode()
    parts['xl/styles.xml'] = b'<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><cellXfs><xf numFmtId="0"/><xf numFmtId="14"/><xf numFmtId="20"/></cellXfs></styleSheet>'
    with zipfile.ZipFile(path, 'w') as z:
        for name, content in parts.items(): z.writestr(name, content)
    result = roster.calculate_roster(path, '가상가', settings())
    assert result['status'] == 'success' and result['data']['expected_amount'] == 96000
    assert result['data']['records'][0]['check_in'] == '09:00'


def test_separate_break_row_and_wrong_date_never_silently_skipped(tmp_path):
    path = tmp_path/'rows.xlsx'
    rows = [['2026년 근무표'], ['이름', '12/14', '12/15'], ['가상가', '09:00-18:00', '휴무'], ['', '(휴게 12:00-13:00)', '']]
    workbook(path, rows)
    result = roster.calculate_roster(path, '가상가', settings())
    assert result['status'] == 'success' and result['data']['expected_amount'] == 96000
    rows[1][2] = '2026-02-30'
    workbook(path, rows)
    result = roster.calculate_roster(path, '가상가', settings())
    assert result['status'] != 'success' and 'expected_amount' not in result['data']


def test_real_hwp_reference_is_read_without_preview_fallback():
    pytest.importorskip('olefile')
    path = Path(__file__).resolve().parents[1]/'reference'/'general_contract_moel_2025.hwp'
    texts, _, failures, _, _ = office.read_hwp(path)
    assert not failures and any('근로' in t for t in texts)
