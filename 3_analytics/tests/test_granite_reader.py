"""가중치 없이 Granite 경계·DocLang 구조 연결을 검사한다. 실제 모델 정확도 테스트가 아니다."""
import sys
from contextlib import nullcontext
from types import SimpleNamespace

import pytest
from PIL import Image

from test_extract import ROOT, load, m3

granite=load(ROOT/'3_analytics/granite_reader.py','test_granite_reader')


def test_structured_text_and_table_conversion(monkeypatch):
    class TextItem:
        def __init__(self):self.text='성명: 홍길동';self.prov=[]
    class TableItem:
        def __init__(self):
            self.prov=[]
            self.data=SimpleNamespace(num_rows=1,num_cols=2,table_cells=[
                SimpleNamespace(start_row_offset_idx=0,start_col_offset_idx=1,text='2500000원'),
                SimpleNamespace(start_row_offset_idx=0,start_col_offset_idx=0,text='월급')])
    monkeypatch.setitem(sys.modules,'docling_core.types.doc',SimpleNamespace(TextItem=TextItem,TableItem=TableItem))
    document=SimpleNamespace(iterate_items=lambda:iter([(TextItem(),0),(TableItem(),0)]))
    text,elements=granite._document_text(document)
    assert text=='성명: 홍길동\n월급 : 2500000원'
    assert elements[1]['kind']=='table' and elements[1]['columns']==2
    result=m3._result([text],['ocr'],[],'image','image',[{'page':1,'elements':elements}],'granite_docling')
    assert result['data']['facts'][0]['needs_review'] is True
    assert '홍길동' not in str(result)
    assert 'text' not in elements[0]  # 위치 자료에 원문 개인정보를 별도로 복제하지 않는다.


def test_granite_routing_is_explicit_and_docx_stays_native(monkeypatch,tmp_path):
    monkeypatch.setenv('M3_OCR_BACKEND','granite')
    expected=(['근로계약서 월급 2500000원'],['ocr'],[],'image','image',[{'page':1}],'granite_docling')
    monkeypatch.setattr(m3,'_granite_module',lambda:SimpleNamespace(read_image=lambda p:expected))
    path=tmp_path/'scan.png'
    with Image.new('RGB',(10,10)) as image:image.save(path)
    result=m3._extract_with_backend('f',str(path),backend='granite')
    assert result['status']=='success' and result['data']['reader_backend']=='granite_docling'
    from test_document_formats import write_docx,p
    path=tmp_path/'contract.docx';write_docx(path,p('근로계약서 월급 2500000원'))
    assert m3.extract_document_facts('f',str(path))['data']['reader_backend']=='native_docx'


@pytest.mark.parametrize('incomplete,truncated',[(False,False),(True,False),(False,True)])
def test_generation_decode_validation_and_no_external_loading(monkeypatch,incomplete,truncated):
    calls={}
    class Inputs(dict):
        def to(self,*args,**kwargs):return self
    class Output:
        def __getitem__(self,key):return [1]* (granite.MAX_NEW_TOKENS if truncated else 3)
    class Processor:
        tokenizer=SimpleNamespace(eos_token='</s>')
        def apply_chat_template(self,messages,**kwargs):
            calls['messages']=messages
            return Inputs(input_ids=SimpleNamespace(shape=(1,4)))
        def decode(self,tokens,**kwargs):
            calls['decode']=kwargs
            return '<doclang><text>test</text>' if incomplete else '<doclang></doclang></s>'
    class Model:
        device='cpu'
        def generate(self,**kwargs):calls['generate']=kwargs;return Output()
    monkeypatch.setitem(sys.modules,'torch',SimpleNamespace(inference_mode=nullcontext))
    monkeypatch.setitem(sys.modules,'docling_core.transforms.deserializer.doclang',SimpleNamespace(
        DocLangDocDeserializer=lambda:SimpleNamespace(deserialize_str=lambda s:s)))
    monkeypatch.setenv('M3_GRANITE_MODEL_DIR','local-model')
    monkeypatch.setattr(granite,'_engine',lambda path,device:(Processor(),Model(),'float32'))
    monkeypatch.setattr(granite,'_document_text',lambda doc:('인식 결과',[]))
    if incomplete or truncated:
        with pytest.raises(ValueError):granite.recognize(None)
    else:
        assert granite.recognize(None)==('인식 결과',[])
        assert calls['decode']['skip_special_tokens'] is False
        assert calls['messages'][0]['content'][1]['text']=='<doclang>'
        assert calls['generate']['do_sample'] is False


def test_engine_is_local_only(monkeypatch,tmp_path):
    calls=[]
    class Loader:
        @staticmethod
        def from_pretrained(path,**kwargs):calls.append(kwargs);return Model()
    class Model:
        def to(self,*args):return self
        def eval(self):return self
    monkeypatch.setitem(sys.modules,'torch',SimpleNamespace(float32='fp32',bfloat16='bf16'))
    monkeypatch.setitem(sys.modules,'transformers',SimpleNamespace(AutoProcessor=Loader,AutoModelForImageTextToText=Loader))
    granite._engine.cache_clear()
    granite._engine(str(tmp_path),'cpu')
    assert all(c['local_files_only'] is True and c['trust_remote_code'] is False for c in calls)
    granite._engine.cache_clear()
