"""실제 DOCX ZIP/XML·이미지 파일을 공개 Tool로 읽고 마스킹·형식 호환을 검사한다."""
import json
import os
import zipfile
from types import SimpleNamespace
from xml.sax.saxutils import escape

import pytest
from PIL import Image, ImageDraw, ImageFont

from test_extract import ROOT, load, m3, assert_contract

NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
CONTENT_TYPES = '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>'


def p(text):
    return f'<w:p><w:r><w:t xml:space="preserve">{escape(text)}</w:t></w:r></w:p>'


def table(rows):
    return '<w:tbl>' + ''.join('<w:tr>'+''.join('<w:tc>'+p(cell)+'</w:tc>' for cell in row)+'</w:tr>' for row in rows)+'</w:tbl>'


def write_docx(path, body, extra=None):
    with zipfile.ZipFile(path,'w',compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('[Content_Types].xml',CONTENT_TYPES)
        archive.writestr('_rels/.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>')
        archive.writestr('word/document.xml',f'<w:document xmlns:w="{NS}"><w:body>{body}<w:sectPr/></w:body></w:document>')
        for key,value in (extra or {}).items():
            archive.writestr(key,value)


@pytest.mark.parametrize('title',['근로계약서','급여명세서'])
def test_docx_compound_names_mask_body_table_and_repeated_names(tmp_path,title,caplog,capsys):
    path=tmp_path/'compound-names.docx'
    write_docx(path,p(title)+p('근로자 성명: 홍길동')+
        table([['대표자 성명','김샘플'],['월급','250만원']])+p('홍길동 / 김샘플'))
    result=m3.extract_document_facts('compound_names',str(path))
    assert_contract(result)
    assert result['status']=='success'
    payload=json.dumps(result,ensure_ascii=False)
    captured=capsys.readouterr()
    for name in ('홍길동','김샘플'):
        assert name not in payload+caplog.text+captured.out+captured.err
    assert result['data']['facts'][0]['value']=='2500000'
    assert result['data']['facts'][0]['needs_review']
    assert result['data']['source_format']=='docx'
    assert result['data']['location_basis']=='docx_block'


@pytest.mark.parametrize('label',['기본급','본봉'])
@pytest.mark.parametrize('context,expected_count',[('종전',0),('미지급',1),('과거 미정산',1)])
def test_docx_amount_context_is_consistent_for_standard_and_alias(tmp_path,label,context,expected_count):
    path=tmp_path/'amount-context.docx'
    write_docx(path,p('급여명세서')+table([[context,label,'240만원']]))
    result=m3.extract_document_facts('amount_context',str(path))
    assert_contract(result)
    assert len(result['data']['facts'])==expected_count
    if expected_count:
        assert result['data']['facts'][0]['value']=='2400000'
        assert result['data']['facts'][0]['needs_review']
    else:
        assert result['status']=='empty'


def test_docx_conflicting_amounts_keep_each_table_row(tmp_path):
    path=tmp_path/'conflicting-amounts.docx'
    write_docx(path,p('근로계약서')+table([['기본급','240만원'],['본봉','250만원']]))
    result=m3.extract_document_facts('conflicting_amounts',str(path))
    assert_contract(result)
    facts=result['data']['facts']
    assert {f['value'] for f in facts}=={'2400000','2500000'}
    assert all(f['needs_review'] for f in facts)
    assert len({f['page'] for f in facts})==2
    assert {loc['row'] for loc in result['data']['source_locations'] if loc['kind']=='table_row'}=={1,2}
    assert sum('같은 항목에 여러 값' in w for w in result['data']['warnings'])==1


@pytest.mark.parametrize('special_row',[
    ['연장근로시간','18:00~20:00'],['연장','근로시간','18:00~20:00'],
])
def test_docx_special_hours_do_not_replace_normal_schedule(tmp_path,special_row):
    path=tmp_path/'work-hours-boundaries.docx'
    write_docx(path,p('근로계약서')+table([
        ['소정근로시간','09:00~18:00'],special_row,['휴게시간','12:00~13:00']]))
    result=m3.extract_document_facts('work_hours_boundary',str(path))
    assert_contract(result)
    work=[f for f in result['data']['facts'] if f['field']=='work_hours']
    assert len(work)==1 and work[0]['value']=='09:00~18:00'
    assert work[0]['needs_review']
    assert next(f for f in result['data']['facts'] if f['field']=='break_time')['value']=='12:00~13:00'


def test_docx_paragraph_table_order_masking_and_locations(tmp_path):
    path=tmp_path/'contract.docx'
    write_docx(path,p('근로계약서')+p('성명: 홍길동')+table([
        ['주민번호','900101-1234567'],['전화번호','010-1234-5678'],['월급','2500000원'],
        ['근무시간','09:00~18:00'],['휴게시간','12:00~13:00'],['계좌번호','123456789012']])+p('홍길동'))
    result=m3.extract_document_facts('f',str(path))
    assert_contract(result)
    assert result['status']=='success'
    d=result['data']
    assert d['source_format']=='docx' and d['location_basis']=='docx_block'
    assert d['reader_backend']=='native_docx'
    facts={f['field']:f for f in d['facts']}
    assert facts['monthly_salary']['value']=='2500000'
    location=next(x for x in d['source_locations'] if x['page']==facts['monthly_salary']['page'])
    assert location['kind']=='table_row' and location['row']==3 and location['physical_page'] is None
    payload=json.dumps(result,ensure_ascii=False)
    assert all(s not in payload for s in ['홍길동','900101-1234567','010-1234-5678','123456789012'])
    assert d['privacy_review_required'] is True
    assert all(f['needs_review'] for f in d['facts'])


def test_docx_payslip_and_header_footer(tmp_path):
    path=tmp_path/'payslip.docx'
    write_docx(path,p('급여명세서')+table([['기본급','2500000원'],['실지급액','2300000원']]),
        {'word/header1.xml':f'<w:hdr xmlns:w="{NS}">{p("성명: 홍길동")}</w:hdr>',
         'word/footer1.xml':f'<w:ftr xmlns:w="{NS}">{p("이메일: dummy@example.com")}</w:ftr>'})
    result=m3.extract_document_facts('f',str(path))
    assert result['status']=='success' and result['data']['kind']=='payslip'
    assert {f['field'] for f in result['data']['facts']}=={'base_salary','net_pay'}
    assert any(x['part']=='word/header1.xml' for x in result['data']['source_locations'])
    assert '홍길동' not in json.dumps(result,ensure_ascii=False)


def test_docx_empty_and_unsupported_content_not_silently_complete(tmp_path):
    path=tmp_path/'empty.docx';write_docx(path,'')
    assert m3.extract_document_facts('f',str(path))['status']=='empty'
    write_docx(path,p('근로계약서 월급 2500000원')+'<w:p><w:r><w:drawing/></w:r></w:p>')
    result=m3.extract_document_facts('f',str(path))
    assert result['status']=='error' and result['data']['facts']
    assert result['missing_inputs']
    assert next(i for i in result['data']['contract_review']['items'] if i['field']=='workplace')['status']=='unreadable'


@pytest.mark.parametrize('suffix,fmt',[('.png','PNG'),('.jpg','JPEG'),('.jpeg','JPEG')])
def test_image_common_response_and_ocr_marking(tmp_path,monkeypatch,suffix,fmt):
    path=tmp_path/('scan'+suffix)
    with Image.new('RGB',(300,200),'white') as image:image.save(path,fmt)
    monkeypatch.setattr(m3,'_ocr_module',lambda:SimpleNamespace(recognize_image=lambda path:'근로계약서\n성명: 홍길동\n월급 2500000원'))
    result=m3.extract_document_facts('f',str(path))
    assert_contract(result)
    assert result['status']=='success' and result['data']['source_format']=='image'
    assert result['data']['location_basis']=='image' and result['data']['pages']==1
    assert all(f['extraction_method']=='ocr' and f['needs_review'] for f in result['data']['facts'])
    assert '홍길동' not in json.dumps(result,ensure_ascii=False)


def test_image_ocr_failure_is_safe(tmp_path,monkeypatch,caplog):
    path=tmp_path/'private.png'
    with Image.new('RGB',(10,10)) as image:image.save(path)
    def fail(path):raise RuntimeError('홍길동 private.png')
    monkeypatch.setattr(m3,'_ocr_module',lambda:SimpleNamespace(recognize_image=fail))
    result=m3.extract_document_facts('f',str(path))
    assert result['status']=='error'
    assert '홍길동' not in caplog.text+json.dumps(result,ensure_ascii=False)


@pytest.mark.parametrize('suffix,data',[('.png',b'not image'),('.docx',b'not zip'),('.doc',b'old word')])
def test_bad_format_rejected(tmp_path,suffix,data):
    path=tmp_path/('bad'+suffix);path.write_bytes(data)
    result=m3.extract_document_facts('f',str(path))
    assert_contract(result)
    assert result['status']=='error'


def test_image_mismatch_and_size_limits(tmp_path,monkeypatch):
    path=tmp_path/'fake.jpg'
    with Image.new('RGB',(100,100)) as image:image.save(path,'PNG')
    assert m3.extract_document_facts('f',str(path))['status']=='error'
    path=tmp_path/'big.png'
    with Image.new('RGB',(100,100)) as image:image.save(path)
    monkeypatch.setattr(m3._format_readers(),'MAX_IMAGE_PIXELS',50)
    assert m3.extract_document_facts('f',str(path))['status']=='error'


def test_image_orientation_and_transparency_preprocessing(tmp_path,monkeypatch):
    ocr=load(ROOT/'3_analytics/document_readers.py','test_format_ocr')
    observed=[]
    def recognize(image):
        observed.append((image.size,image.mode,image.getpixel((0,0))))
        return SimpleNamespace(txts=['인식 결과'])
    monkeypatch.setattr(ocr,'_engine',lambda:recognize)
    path=tmp_path/'rotated.jpg'
    with Image.new('RGB',(40,80),'white') as image:
        exif=Image.Exif();exif[274]=6
        image.save(path,exif=exif)
    assert ocr.recognize_image(path)=='인식 결과'
    assert observed[-1][:2]==((80,40),'RGB')
    path=tmp_path/'alpha.png'
    with Image.new('RGBA',(40,80),(0,0,0,0)) as image:image.save(path)
    ocr.recognize_image(path)
    assert observed[-1][2]==(255,255,255)


def test_ocr_coordinates_and_missing_scores_preserve_string_api(tmp_path,monkeypatch):
    readers=load(ROOT/'3_analytics/document_readers.py','test_positions_reader')
    monkeypatch.setattr(readers,'_engine',lambda:lambda image:SimpleNamespace(
        txts=['기본급','2400000원'],boxes=[[[1,2],[81,2],[81,22],[1,22]],
            [[100,2],[200,2],[200,22],[100,22]]],scores=[.97,float('nan')]))
    path=tmp_path/'positions.png'
    with Image.new('RGB',(300,100),'white') as image:image.save(path)
    text=readers.recognize_image(path)
    assert isinstance(text,str) and text=='기본급\n2400000원'
    assert text.image_size==[300,100]
    assert text.ocr_tokens[0]['confidence']==.97
    assert text.ocr_tokens[1]['confidence'] is None


def test_docx_container_limits_and_entities(tmp_path,monkeypatch):
    path=tmp_path/'bad.docx';write_docx(path,p('근로계약서'))
    readers=m3._format_readers()
    with monkeypatch.context() as patch:
        patch.setattr(readers,'MAX_ZIP_BYTES',10)
        assert m3.extract_document_facts('f',str(path))['status']=='error'
    write_docx(path,p('근로계약서'),{'word/vbaProject.bin':b'macro'})
    assert m3.extract_document_facts('f',str(path))['status']=='error'
    malicious='<!DOCTYPE x [<!ENTITY secret "private">]><w:document xmlns:w="'+NS+'"><w:body/></w:document>'
    write_docx(path,'')
    # 별도 정상 ZIP에 DTD 포함 본문을 넣어 XML 단계의 거부 여부를 확인한다.
    with zipfile.ZipFile(path,'w') as z:
        z.writestr('[Content_Types].xml',CONTENT_TYPES)
        z.writestr('word/document.xml',malicious.encode('utf-16'))
    assert m3.extract_document_facts('f',str(path))['status']=='error'


@pytest.mark.skipif(os.getenv('RUN_OCR_INTEGRATION')!='1',reason='실제 OCR 모델 필요')
@pytest.mark.parametrize('suffix,fmt',[('.png','PNG'),('.jpg','JPEG')])
def test_real_image_ocr(tmp_path,suffix,fmt):
    path=tmp_path/('scan'+suffix)
    with Image.new('RGB',(1600,700),'white') as image:
        draw=ImageDraw.Draw(image);font=ImageFont.truetype('C:/Windows/Fonts/malgun.ttf',60)
        for y,text in [(70,'근로계약서'),(220,'성명: 홍길동'),(370,'월급 2500000원')]:draw.text((70,y),text,font=font,fill='black')
        image.save(path,fmt)
    result=m3.extract_document_facts('f',str(path))
    assert result['status']=='success'
    assert any(f['field']=='monthly_salary' and f['value']=='2500000' for f in result['data']['facts'])
    assert '홍길동' not in json.dumps(result,ensure_ascii=False)
