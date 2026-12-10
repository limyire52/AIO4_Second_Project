"""Production child processes must resolve project packages without PYTHONPATH."""
from importlib import import_module
from pathlib import Path
import zipfile

import pytest

extract = import_module('3_analytics.extract')
ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize('suffix', ['xlsx', 'hwpx', 'hwp'])
def test_office_worker_resolves_root_from_unrelated_cwd(tmp_path, monkeypatch, suffix):
    if suffix == 'hwp':
        pytest.importorskip('olefile')
        path = ROOT/'3_analytics/reference/general_contract_moel_2025.hwp'
    elif suffix == 'xlsx':
        from test_roster_office import workbook
        path = tmp_path/'contract.xlsx'
        workbook(path, [['근로계약서'], ['월급', '2500000원']])
    else:
        path = tmp_path/'contract.hwpx'
        with zipfile.ZipFile(path, 'w') as z:
            z.writestr('mimetype', 'application/hwp+zip')
            z.writestr('Contents/section0.xml', '<sec xmlns:p="urn:p"><p:p><p:run><p:t>근로계약서 월급 2500000원</p:t></p:run></p:p></sec>')
    monkeypatch.delenv('PYTHONPATH', raising=False)
    monkeypatch.chdir(tmp_path)
    request = extract.Input(file_id='worker_check', file_path=str(path))
    result = extract._run_basic_worker(request, {'timeout': 30})
    assert result['status'] in {'success', 'empty'}, result.get('error')
    assert result['data']['source_format'] == suffix
    assert any(result['data']['masked_pages'])
