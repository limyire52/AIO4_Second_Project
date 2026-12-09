"""API는 명시적 요청·검토된 텍스트만 사용하고 기본 분석을 보존한다."""
import json
import pytest
from test_extract import ROOT, load, m3


@pytest.fixture
def api(monkeypatch):
    module=load(ROOT/'3_analytics/precision.py','test_openai_precision')
    monkeypatch.setattr(module,'_module',lambda name: m3 if name=='extract' else None)
    monkeypatch.setattr(module,'_source_hash',lambda path:'stable')
    monkeypatch.setattr(module,'_assert_source',lambda *args:None)
    monkeypatch.setattr(module,'_openai_settings',lambda path=None:{'OPENAI_API_KEY':'fake-secret','M3_OPENAI_MODEL':'test-model'})
    monkeypatch.setattr(m3,'extract_document_facts',lambda *args: m3._result(['급여명세서\n기본급 2500000원'],['text'],[]))
    return module


def test_no_approval_never_sends(api,monkeypatch):
    monkeypatch.setattr(api,'_call_openai',lambda *args:pytest.fail('검토 전 API 호출'))
    result=api.analyze_document_with_openai('f','not-used.pdf','기본급 2500000원')
    assert result['status']=='missing_input' and result['data']['basic_result']['data']['facts']


def test_valid_evidence_preserves_basic_and_marks_candidates(api,monkeypatch):
    text='기본급 2500000원'
    candidate=api.OpenAIExtraction(document_type='payroll',facts=[api.OpenAIFact(
        field='base_salary',value='2500000',unit='원',page=1,evidence=text)],line_items=[])
    monkeypatch.setattr(api,'_call_openai',lambda settings,payload,timeout:candidate)
    result=api.analyze_document_with_openai('f','not-used.pdf',text,True)
    assert result['status']=='success' and result['data']['automatic_overwrite'] is False
    assert result['data']['api_result']['facts'][0]['needs_review']


def test_text_api_repeated_candidates_remain_separate_and_need_confirmation(api,monkeypatch):
    item = api.OpenAIItem(category='지급',name='식대',amount='100000',page=1,evidence='식대 100000원')
    candidate = api.OpenAIExtraction(document_type='payroll',facts=[],line_items=[item,item.model_copy()])
    monkeypatch.setattr(api,'_call_openai',lambda *args:candidate)
    result = api.analyze_document_with_openai('f','unused','식대 100000원\n식대 100000원',True)
    items = result['data']['api_result']['line_items']
    assert result['status']=='success' and len(items)==2
    assert items[0]['occurrence_id']!=items[1]['occurrence_id']
    assert all(i['possible_repeat'] and i['automatic_sum_allowed'] is False for i in items)
    assert result['data']['api_result']['repeat_groups'][0]['count']==2 and result['missing_inputs']


def test_unsubstantiated_value_and_exception_never_leak(api,monkeypatch):
    candidate=api.OpenAIExtraction(document_type='payroll',facts=[api.OpenAIFact(
        field='base_salary',value='9999999',unit='원',page=1,evidence='기본급 2500000원')],line_items=[])
    monkeypatch.setattr(api,'_call_openai',lambda *args:candidate)
    assert api.analyze_document_with_openai('f','unused','기본급 2500000원',True)['status']=='error'
    def fail(*args):raise RuntimeError('fake-secret PRIVATE BODY')
    monkeypatch.setattr(api,'_call_openai',fail)
    result=api.analyze_document_with_openai('f','unused','기본급 2500000원',True)
    assert result['data']['basic_result']['data']['facts']
    assert 'fake-secret' not in json.dumps(result) and 'PRIVATE BODY' not in json.dumps(result)


def test_env_file_does_not_override_process_or_mutate_it(tmp_path,monkeypatch):
    module=load(ROOT/'3_analytics/precision.py','test_env_loader')
    path=tmp_path/'.env';path.write_text('OPENAI_API_KEY="file-secret"\nM3_OPENAI_MODEL=file-model\n',encoding='utf8')
    monkeypatch.setenv('OPENAI_API_KEY','process-secret');monkeypatch.delenv('M3_OPENAI_MODEL',raising=False)
    settings=module._openai_settings(path)
    assert settings=={'OPENAI_API_KEY':'process-secret','M3_OPENAI_MODEL':'file-model'}


def test_numeric_substring_is_not_evidence(api,monkeypatch):
    candidate=api.OpenAIExtraction(document_type='payroll',facts=[api.OpenAIFact(
        field='base_salary',value='2500',unit='원',page=1,evidence='기본급 2500000원')],line_items=[])
    monkeypatch.setattr(api,'_call_openai',lambda *args:candidate)
    assert api.analyze_document_with_openai('f','unused','기본급 2500000원',True)['status']=='error'


def test_formatted_api_amounts_have_exact_numeric_evidence(api):
    assert api._api_value_has_evidence(m3,'gross_pay','8,446,920','지급총액: 8,446,920원')
    assert not api._api_value_has_evidence(m3,'gross_pay','8446','지급총액: 8,446,920원')


def test_http_payload_is_fixed_endpoint_and_not_stored(monkeypatch):
    import urllib.request
    module=load(ROOT/'3_analytics/precision.py','test_api_transport')
    payload={'document_type':'payroll','facts':[],'line_items':[]}
    response={'status':'completed','output':[{'type':'message','content':[{'type':'output_text','text':json.dumps(payload)}]}]}
    class Response:
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def read(self,limit):return json.dumps(response).encode()
    class Opener:
        def open(self,request,timeout):
            assert request.full_url=='https://api.openai.com/v1/responses'
            data=json.loads(request.data)
            assert data['store'] is False and 'tools' not in data
            assert data['input'][0]['content'][0]['text']=='기본급 2500000원'
            assert data['text']['format']['strict'] is True
            assert timeout==20
            return Response()
    monkeypatch.setattr(urllib.request,'build_opener',lambda *args:Opener())
    candidate=module._call_openai({'OPENAI_API_KEY':'dummy','M3_OPENAI_MODEL':'test-model'},'기본급 2500000원',20)
    assert candidate.document_type=='payroll'
