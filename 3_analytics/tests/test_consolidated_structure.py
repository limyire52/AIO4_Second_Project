"""기존 핵심 모듈과 명부 확장 구조·공개 인터페이스를 검사한다."""
import inspect

from test_extract import ROOT,load,m3


def test_core_and_roster_modules_and_no_duplicate_sources():
    folder=ROOT/'3_analytics'
    assert {p.name for p in folder.glob('*.py')}=={
        'extract.py','document_readers.py','document_check.py','granite_reader.py',
        'precision.py','template_search.py','calc.py',
        'office_readers.py','roster_conversation.py','roster_headers.py',
        'roster_payroll.py','roster_readers.py','work_records.py'}
    assert not (folder/'DEPLOYMENT.md').exists()
    assert m3._ocr_module() is m3._format_readers()


def test_public_parameters_preserved():
    expected={
        'extract':{'extract_document_facts':['file_id','file_path']},
        'calc':{'calculate_labor':['calc_type','inputs']},
        'template_search':{'search_standard_templates':['query','template_id','limit']},
        'precision':{'analyze_document_precisely':['file_id','file_path','pages','timeout_seconds'],
                     'run_worker':['path','pages','timeout_seconds','config']},
        'document_check':{'check_contract':['texts','methods','kind','failures'],
                          'check_payslip':['texts','methods','kind','failures','common'],
                          'compare_results':['basic','precise','analyzed_pages']},
        'document_readers':{'recognize_page':['path','number'],'recognize_image':['path'],'read_docx':['path']},
    }
    for name,functions in expected.items():
        module=load(ROOT/'3_analytics'/(name+'.py'),'consolidated_'+name)
        for function,parameters in functions.items():
            assert list(inspect.signature(getattr(module,function)).parameters)==parameters
