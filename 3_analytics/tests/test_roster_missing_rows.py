"""Incomplete person binding must never silently reduce a wage total."""
import json
from importlib import import_module

import pytest
from test_roster_office import workbook, settings
import zipfile

engine = import_module('3_analytics.roster_payroll')


@pytest.mark.parametrize('name_cell', ['', '   '])
def test_vertical_unnamed_work_row_blocks_total(tmp_path, name_cell):
    path = tmp_path/'missing-name.xlsx'
    workbook(path, [['이름','날짜','출근','퇴근','휴게'],
        ['가상가','2026-12-14','09:00','18:00','12:00-13:00'],
        [name_cell,'2026-12-15','09:00','18:00','12:00-13:00']])
    result = engine.calculate_roster(path, '가상가', settings())
    assert result['status'] == 'missing_input'
    assert len(result['data']['records']) == 1
    assert 'expected_amount' not in result['data']
    assert result['data']['record_issues']
    assert any('이름' in issue for issue in result['missing_inputs'])
    assert '가상가' not in json.dumps(result, ensure_ascii=False)


def test_horizontal_unnamed_shift_blocks_total(tmp_path):
    path = tmp_path/'horizontal.xlsx'
    workbook(path, [['이름','2026-12-14','2026-12-15'],
        ['가상가','09:00-18:00 (휴게 12:00-13:00)','휴무'],
        ['','09:00-18:00 (휴게 12:00-13:00)','휴무']])
    result = engine.calculate_roster(path, '가상가', settings())
    assert result['status'] == 'missing_input'
    assert 'expected_amount' not in result['data']


def test_explicit_other_worker_and_blank_separator_do_not_block(tmp_path):
    path = tmp_path/'complete.xlsx'
    workbook(path, [['이름','날짜','출근','퇴근','휴게'],
        ['가상가','2026-12-14','09:00','18:00','12:00-13:00'],
        ['','','','',''], ['메모: 원본 대조 필요'],
        ['가상나','2026-12-15','09:00','21:00','12:00-13:00']])
    result = engine.calculate_roster(path, '가상가', settings())
    assert result['status'] == 'success'
    assert result['data']['expected_amount'] == 96000


def test_explicit_break_continuation_is_not_an_unnamed_shift(tmp_path):
    path = tmp_path/'break.xlsx'
    workbook(path, [['이름','2026-12-14','2026-12-15'],
        ['가상가','09:00-18:00','09:00-18:00'],
        ['','휴게 12:00-13:00','휴게 12:00-13:00']])
    result = engine.calculate_roster(path, '가상가', settings())
    assert result['status'] == 'success'
    assert result['data']['expected_amount'] == 192000


def test_merged_name_cell_cannot_hide_second_date(tmp_path):
    path = tmp_path/'merged.xlsx'
    workbook(path, [['이름','날짜','출근','퇴근','휴게'],
        ['가상가','2026-12-14','09:00','18:00','12:00-13:00'],
        ['','2026-12-15','09:00','18:00','12:00-13:00']])
    with zipfile.ZipFile(path) as archive:
        parts = {key: archive.read(key) for key in archive.namelist()}
    key = 'xl/worksheets/sheet1.xml'
    parts[key] = parts[key].replace(b'</worksheet>', b'<mergeCells><mergeCell ref="A2:A3"/></mergeCells></worksheet>')
    with zipfile.ZipFile(path, 'w') as archive:
        for key, value in parts.items(): archive.writestr(key, value)
    result = engine.calculate_roster(path, '가상가', settings())
    assert result['status'] == 'missing_input'
    assert 'expected_amount' not in result['data']


def test_dialogue_keeps_partial_record_warning_after_conditions_confirmed(tmp_path):
    path = tmp_path/'dialogue.xlsx'
    workbook(path, [['이름','날짜','출근','퇴근','휴게'],
        ['가상가','2026-12-14','09:00','18:00','12:00-13:00'],
        ['','2026-12-15','판독 불가','판독 불가','12:00-13:00']])
    dialogue = import_module('3_analytics.roster_conversation')
    result, _ = dialogue.calculate(path, '가상가', 'test-only', manual=settings())
    assert result['status'] == 'missing_input'
    assert len(result['data']['records']) == 1
    assert 'expected_amount' not in result['data']
    assert any('이름이 비어' in issue for issue in result['missing_inputs'])
