"""Real PDF/HWPX/HWP/PNG/JPEG tables use the same deterministic wage engine."""
from importlib import import_module
from pathlib import Path
import json
import struct
import zipfile
from xml.sax.saxutils import escape

import pytest

readers = import_module('3_analytics.roster_readers')
dialogue = import_module('3_analytics.roster_conversation')
NOTES = ['2026년 12월 실제 근무기록', '통상시급 12,000원',
         '상시 근로자 5인 이상, 성인, 일반 근로시간제', '휴일은 일요일만, 공휴일 없음']
ROWS = [['이름','날짜','출근','퇴근','휴게'],
        ['가상가','2026-12-14','09:00','18:00','12:00-13:00'],
        ['가상나','2026-12-14','09:00','21:00','12:00-13:00']]


def hwpx(path, rows=ROWS, merged=False):
    def p(text): return '<p><run><t>'+escape(text)+'</t></run></p>'
    table = '<tbl>'+''.join('<tr>'+''.join(
        f'<tc><cellAddr colAddr="{c}" rowAddr="{r}"/><cellSpan colSpan="1" rowSpan="{2 if merged and r==1 and c==0 else 1}"/>'+p(t)+'</tc>'
        for c,t in enumerate(row))+'</tr>' for r,row in enumerate(rows))+'</tbl>'
    with zipfile.ZipFile(path,'w') as z:
        z.writestr('mimetype','application/hwp+zip')
        z.writestr('Contents/section0.xml','<sec>'+''.join(p(t) for t in NOTES)+'<p><run>'+table+'</run></p></sec>')


def hwp(path, rows=ROWS):
    """Minimal genuine OLE/HWP5 fixture, uncompressed regular-sector streams."""
    def record(tag,level,data):
        size=len(data)
        return struct.pack('<I',tag|(level<<10)|(min(size,4095)<<20))+(struct.pack('<I',size) if size>=4095 else b'')+data
    body=b''.join(record(66,0,b'\0'*22)+record(67,1,t.encode('utf-16le')) for t in NOTES)
    body+=record(71,1,b' lbt'+b'\0'*42)+record(77,2,struct.pack('<IHH',0,len(rows),len(rows[0]))+b'\0'*16)
    for r,row in enumerate(rows):
        for c,text in enumerate(row):
            body+=record(72,2,struct.pack('<IIHHHH',1,0,c,r,1,1)+b'\0'*18)
            body+=record(66,3,b'\0'*22)+record(67,4,text.encode('utf-16le'))
    padding=4096-((len(body)+4)%4096)
    body+=record(0,0,b'\0'*padding)
    if len(body)%512: body+=b'\0'*(512-len(body)%512)
    header=bytearray(512); header[:8]=bytes.fromhex('d0cf11e0a1b11ae1')
    struct.pack_into('<HHHH',header,24,0x3e,3,0xfffe,9);struct.pack_into('<H',header,32,6)
    struct.pack_into('<IIIIIIIII',header,40,0,1,1,0,4096,0xfffffffe,0,0xfffffffe,0)
    struct.pack_into('<109I',header,76,0,*([0xffffffff]*108))
    def directory(name,kind,start,size,left=0xffffffff,right=0xffffffff,child=0xffffffff):
        d=bytearray(128);n=(name+'\0').encode('utf-16le');d[:len(n)]=n
        struct.pack_into('<HBBIII',d,64,len(n),kind,1,left,right,child)
        struct.pack_into('<IQ',d,116,start,size);return bytes(d)
    directory_data=directory('Root Entry',5,0xfffffffe,0,child=1)+directory('FileHeader',2,2,4096,right=2)+directory('BodyText',1,0,0,child=3)+directory('Section0',2,10,len(body))
    fileheader=bytearray(4096);fileheader[:17]=b'HWP Document File';fileheader[35]=5
    count=10+len(body)//512
    fat=[0xfffffffd,0xfffffffe]+list(range(3,10))+[0xfffffffe]+list(range(11,count))+[0xfffffffe]
    fat+= [0xffffffff]*(128-len(fat))
    path.write_bytes(header+struct.pack('<128I',*fat)+directory_data+fileheader+body)


@pytest.mark.parametrize('suffix', ['.hwpx','.hwp'])
def test_hangul_real_table_and_followup(tmp_path,suffix):
    path=tmp_path/('roster'+suffix)
    (hwp if suffix=='.hwp' else hwpx)(path)
    result,state=dialogue.calculate(path,'가상가의 임금 계산','local-token')
    assert len(result['data']['records'])==1
    assert result['data']['hourly_wage']=='12000'
    result,state=dialogue.calculate(path,'','local-token',state,'주휴·유급휴일은 제외')
    assert result['status']=='success',result['missing_inputs']
    assert result['data']['expected_amount']==96000
    assert '가상가' not in json.dumps((result,state),ensure_ascii=False)
    # Existing preview reader must retain source block correspondence.
    texts,*_=readers.office.read_office(path)
    assert any('가상가' in t for t in texts)


def test_hwpx_merged_rows_block_total(tmp_path):
    path=tmp_path/'merged.hwpx';hwpx(path,merged=True)
    result,_=dialogue.calculate(path,'가상가 근무분만','t')
    assert result['status']=='missing_input'
    assert any('병합' in item for item in result['missing_inputs'])
    assert not result['data'].get('expected_amount')


@pytest.mark.parametrize('name,expected',[('김하늘',960000),('이도윤',1086000),('박서연',1080000),('최민준',744000),('정지우',1344000)])
def test_actual_pdf_matches_excel(name,expected):
    path=Path('C:/Users/Playdata/Downloads/근무표.pdf')
    if not path.exists(): pytest.skip('user local PDF unavailable')
    result,_=dialogue.calculate(path,name+' 임금 계산, 주휴·유급휴일은 제외','t')
    assert result['status']=='success',result['missing_inputs']
    assert result['data']['expected_amount']==expected
    assert '2026-12-26' not in dialogue.document_info(readers.read_roster(path),name)['options']['holiday_dates']


def test_ocr_missing_models_never_downloads(monkeypatch,tmp_path):
    from PIL import Image
    monkeypatch.setenv('M3_RAPIDOCR_MODEL_DIR',str(tmp_path/'missing-models'))
    path=tmp_path/'image.png';Image.new('RGB',(100,100),'white').save(path)
    with pytest.raises(ValueError,match='승인'):readers.read_roster(path)


@pytest.mark.parametrize('suffix',['.png','.jpg','.pdf'])
def test_actual_local_ocr_cells_require_confirmation(tmp_path,suffix):
    import pymupdf
    source=Path('C:/Users/Playdata/Downloads/근무표.pdf')
    if not source.exists() or not readers._local_ocr_ready():pytest.skip('local source or installed models unavailable')
    path=tmp_path/('scanned'+suffix)
    with pymupdf.open(source) as doc:
        pix=doc[0].get_pixmap(matrix=pymupdf.Matrix(200/72,200/72),alpha=False)
        if suffix=='.pdf':
            with pymupdf.open() as scanned:
                page=scanned.new_page(width=doc[0].rect.width,height=doc[0].rect.height)
                page.insert_image(page.rect,stream=pix.tobytes('png'));scanned.save(path)
        else:pix.save(path)
    sheets=readers.read_roster(path)
    first,state=dialogue.calculate(path,'김하늘 임금 계산, 주휴·유급휴일은 제외, 휴일 날짜: 2026-12-20','t',sheets=sheets)
    assert len(first['data']['records'])==7,first['missing_inputs']
    assert first['data']['hourly_wage']=='12000'
    assert not first['data'].get('expected_amount')
    assert any('판독' in q for q in first['missing_inputs'])
    negative,state=dialogue.calculate(path,'','t',state,'판독 확인 못했어요',sheets=sheets)
    assert not negative['data'].get('expected_amount')
    result,state=dialogue.calculate(path,'','t',state,'판독 확인',sheets=sheets)
    assert result['status']=='success',result['missing_inputs']
    assert result['data']['expected_amount']==480000
    assert '김하늘' not in json.dumps((result,state),ensure_ascii=False)
    revoked,state=dialogue.calculate(path,'','t',state,'판독 확인 취소',sheets=sheets)
    assert not revoked['data'].get('expected_amount')
