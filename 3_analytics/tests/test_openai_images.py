import copy
import hashlib
import json
import pytest
from PIL import Image
from test_extract import ROOT, load, m3


@pytest.fixture
def vision():
    return load(ROOT/'3_analytics/precision.py','vision_tests')


@pytest.fixture
def reviewed(tmp_path):
    image=Image.new('RGB',(100,200),'white')
    from PIL import ImageDraw
    ImageDraw.Draw(image).rectangle((0,0,100,40),fill='black')
    path=tmp_path/'page.png';image.save(path)
    manifest={'version':1,'source_sha256':'source','images':[{'page':1,'image':'page.png','sha256':hashlib.sha256(path.read_bytes()).hexdigest(),'redactions':[[0,0,1,.2]]}]}
    target=tmp_path/'review.json';target.write_text(json.dumps(manifest))
    return target,manifest


def test_reviewed_pixels_only_and_three_views(vision,reviewed):
    target,_=reviewed
    assets=vision._vision_assets(target,'source',1)
    assert len(assets)==3 and all(a['url'].startswith('data:image/png;base64,') for a in assets)


@pytest.mark.parametrize('change',['source','image','black','path','page'])
def test_bad_manifest_blocks_assets(vision,reviewed,change):
    target,manifest=reviewed
    if change=='source':manifest['source_sha256']='other'
    if change=='image':manifest['images'][0]['sha256']='modified'
    if change=='black':manifest['images'][0]['redactions']=[[0,0,1,.8]]
    if change=='path':manifest['images'][0]['image']='../page.png'
    if change=='page':manifest['images'][0]['page']=True
    target.write_text(json.dumps(manifest))
    with pytest.raises((ValueError,OSError)):vision._vision_assets(target,'source',1)


@pytest.mark.parametrize('box',[[0,0,0,1],[0,0,2,1],[0,0,float('nan'),1],[False,0,1,1]])
def test_invalid_boxes(vision,box):
    with pytest.raises(ValueError):vision._review_box(box,100,200)


def test_conflicts_preserve_basic_and_require_review(vision):
    basic={'data':{'statement_details':{'critical_amounts':{'net_pay':[{'value':'100'}]},'dates':{},'line_items':[]}}}
    original=copy.deepcopy(basic)
    api={'facts':[{'field':'net_pay','value':'200','page':1,'evidence':'실수령액 200원','image_index':1,'bbox':[1,1,50,50]}],'line_items':[]}
    merged=vision.merge_vision_candidates(basic,api)
    assert basic==original and len(merged['critical_amounts']['net_pay'])==2
    assert merged['conflicts'] and merged['automatic_overwrite'] is False


def test_repeated_vision_rows_and_baseline_candidates_are_preserved(vision):
    basic = m3._result(['급여명세서\n식대 100000원'], ['text'], [])
    original = copy.deepcopy(basic)
    item = dict(category='지급', name='식대', amount='100000', page=1,
                evidence='식대 100000원', image_index=1, bbox=[10.,10.,90.,30.])
    other = dict(item, bbox=[10.,50.,90.,70.])
    api = dict(facts=[], line_items=[item, other, copy.deepcopy(item)])
    merged = vision.merge_vision_candidates(basic, api)
    assert basic == original
    assert len(merged['line_items']) == 3  # 기본 행 + 서로 다른 API 위치 2개
    assert len({i['occurrence_id'] for i in merged['line_items']}) == 3
    assert all(i['possible_repeat'] and i['automatic_sum_allowed'] is False for i in merged['line_items'])
    assert merged['repeat_groups'][0]['count'] == 3
    check = next(c for c in merged['arithmetic']['checks'] if c['check'] == 'item_sum_지급')
    assert check['observed_sum'] is None


def test_repeated_vision_values_on_different_pages_are_preserved(vision):
    basic = {'data':{'statement_details':{'critical_amounts':{}, 'dates':{}, 'line_items':[]}}}
    item = dict(category='지급', name='식대', amount='100000', page=1,
                evidence='식대 100000원', image_index=1, bbox=[10.,10.,90.,30.])
    api = dict(facts=[], line_items=[item, dict(item, page=2, image_index=2)])
    merged = vision.merge_vision_candidates(basic, api)
    assert [i['page'] for i in merged['line_items']] == [1, 2]
    assert merged['repeat_groups'][0]['count'] == 2


def test_visual_transcription_is_not_independent_verification(vision):
    fact=vision.VisionFact(field='net_pay',value='200',unit='원',image_index=1,bbox=[1.,1.,90.,90.],evidence='실수령액 200원',legible=True)
    result=vision._validated_vision_result(vision.VisionExtraction(document_type='payroll',facts=[fact],line_items=[]),[{'width':100,'height':200,'page':1,'sha256':'hash'}])
    assert result['facts'][0]['evidence_verification']=='model_visual_transcription_only'
    assert result['human_confirmation_required']
    fact.value='20'
    result=vision._validated_vision_result(vision.VisionExtraction(document_type='payroll',facts=[fact],line_items=[]),[{'width':100,'height':200,'page':1,'sha256':'hash'}])
    assert not result['facts'] and result['rejected']


def test_no_confirmation_never_calls_network(vision,monkeypatch):
    monkeypatch.setattr(m3,'extract_document_facts',lambda *a:{'data':{'masked':True}})
    monkeypatch.setattr(vision,'_module',lambda _:m3)
    monkeypatch.setattr(vision,'_call_openai_vision',lambda *a:pytest.fail('unapproved send'))
    assert vision.analyze_document_images_with_openai('x','unused.pdf','unused')['status']=='missing_input'


def test_vision_request_contains_only_approved_assets(vision,monkeypatch):
    def send(settings,body,timeout):
        content=body['input'][0]['content']
        assert body['store'] is False and body['text']['format']['strict'] is True
        assert [x['image_url'] for x in content if x['type']=='input_image']==['data:image/png;base64,approved']
        return {'status':'completed','output':[{'type':'message','content':[{'type':'output_text','text':json.dumps({'document_type':'unknown','facts':[],'line_items':[]})}]}]}
    monkeypatch.setattr(vision,'_openai_http',send)
    result,_=vision._call_openai_vision({'M3_OPENAI_MODEL':'fake'},[{'page':1,'url':'data:image/png;base64,approved'}],'unknown',30)
    assert result.document_type=='unknown'


@pytest.mark.parametrize('failure',['network','source_changed',None])
def test_api_failure_or_source_change_preserves_basic(vision,reviewed,monkeypatch,failure):
    target,_=reviewed
    basic={'status':'empty','data':{'masked':True,'privacy_review_required':True,'pages':1,'statement_details':{}}}
    monkeypatch.setattr(vision,'_module',lambda _:m3)
    monkeypatch.setattr(m3,'extract_document_facts',lambda *a:copy.deepcopy(basic))
    monkeypatch.setattr(vision,'_source_hash',lambda *a:'source')
    monkeypatch.setattr(vision,'_openai_settings',lambda *a:{'OPENAI_API_KEY':'fake','M3_OPENAI_MODEL':'fake'})
    def stable(*a):
        if failure=='source_changed':raise ValueError('private changed source')
    monkeypatch.setattr(vision,'_assert_source',stable)
    def call(*a):
        if failure=='network':raise RuntimeError('fake PRIVATE BODY')
        return vision.VisionExtraction(document_type='unknown',facts=[],line_items=[]),{}
    monkeypatch.setattr(vision,'_call_openai_vision',call)
    result=vision.analyze_document_images_with_openai('x',target.parent/'page.png',target,True,30,target.parent/'absent.env')
    assert result['data']['basic_result']==basic
    assert result['status']==('error' if failure else 'success')
    assert 'PRIVATE BODY' not in json.dumps(result) and 'private changed source' not in json.dumps(result)


def test_currency_is_not_accepted_as_numeric_value(vision):
    assert vision._api_value_has_evidence(m3,'net_pay','-1200','정산 -1,200원')
    assert not vision._api_value_has_evidence(m3,'net_pay','₩1200','정산 ₩1,200')


def test_only_exact_visible_item_label_maps_to_critical_field(vision):
    def item(name):return vision.VisionItem(category='산정기초',name=name,amount='1200',image_index=1,bbox=[1.,1.,90.,90.],evidence=name+' 1,200원',legible=True)
    candidate=vision.VisionExtraction(document_type='annual_leave',facts=[],line_items=[item('1일 통상임금'),item('비슷한 임금')])
    result=vision._validated_vision_result(candidate,[{'width':100,'height':200,'page':1,'sha256':'hash'}])
    assert [(x['field'],x['value']) for x in result['facts']]==[('daily_ordinary_wage','1200')]
