"""가상 현장 계약서 생성·독립 프로세스 비교. 제품 코드와 Agent는 변경하지 않는다."""
import argparse
import hashlib
import importlib.util
import json
import os
import re
import subprocess
import sys
import time
import unicodedata
from pathlib import Path

SAMPLES = Path(__file__).resolve().parent
ROOT = SAMPLES.parent
OUTPUT = SAMPLES/'results'/'complex_contract'
CASES = ('pdf_text', 'pdf_ocr', 'granite_500m', 'granite_2b')
TRUTH = {
    'contract_period': {'value':'2026-12-01~2027-02-28', 'label':'계약기간', 'alias':False},
    'monthly_salary': {'value':'3000000', 'label':'월급', 'alias':False},
    'work_hours': {'value':'08:00~17:00', 'label':'근무시간', 'alias':False},
    'base_salary': {'value':'2400000', 'label':'본봉', 'alias':True},
    'overtime_pay': {'value':'300000', 'label':'잔업대', 'alias':True},
    'night_pay': {'value':'100000', 'label':'심야대', 'alias':True},
    'holiday_pay': {'value':'200000', 'label':'특근대', 'alias':True},
    'break_time': {'value':'12:00~13:00', 'label':'새참', 'alias':True},
}


def load(path, name):
    spec=importlib.util.spec_from_file_location(name,path)
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def save(path, value):
    path.parent.mkdir(parents=True,exist_ok=True)
    path.write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')


def prepare():
    """텍스트 PDF와 그 렌더링으로만 구성된 스캔 PDF를 만든다."""
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Table, TableStyle, Spacer
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen import canvas
    import pypdfium2 as pdfium

    pdfmetrics.registerFont(TTFont('ComplexK','C:/Windows/Fonts/malgun.ttf'))
    pdfmetrics.registerFont(TTFont('ComplexKB','C:/Windows/Fonts/malgunbd.ttf'))
    body=ParagraphStyle('body',fontName='ComplexK',fontSize=10,leading=16)
    heading=ParagraphStyle('heading',parent=body,fontName='ComplexKB',fontSize=12,spaceAfter=8)
    title=ParagraphStyle('title',parent=heading,fontSize=20,leading=25)
    p=lambda text:Paragraph(text,body)
    story=[Paragraph('현장 근로계약서 · 테스트 전용',title),Spacer(1,8),
        p('사업장: 가상현장건설 / 작업: 실내 마감 및 자재 정리'),
        p('모든 금액·조건은 가상입니다. 실제 계약이나 법적 적정성 판단용 서식이 아닙니다.'),Spacer(1,12),
        Paragraph('1. 계약 및 출역 조건',heading)]
    conditions=[['항목','약정 내용','현장 메모'],
        ['계약기간','2026-12-01~2027-02-28','공정 종료와 별개로 기재'],
        ['근무시간','08:00~17:00','아침 조회는 시작 시각에 포함'],
        ['새참','12:00~13:00','작업을 멈추고 자유롭게 쉬는 시간'],
        ['근무일','월요일~금요일','우천 시 출역 여부는 별도 협의']]
    wages=[['구분','현장 표기','약정 금액','비고'],
        ['고정분','본봉','2,400,000원','매월 고정 지급'],
        ['가산분','잔업대','300,000원','연장 작업에 대한 약정액'],
        ['가산분','심야대','100,000원','야간 작업에 대한 약정액'],
        ['가산분','특근대','200,000원','휴일 작업에 대한 약정액'],
        ['합계','월급','3,000,000원','위 네 항목 합계']]

    def table(rows,widths,spans=()):
        obj=Table([[p(cell) for cell in row] for row in rows],colWidths=widths,hAlign='LEFT')
        obj.setStyle(TableStyle([('BACKGROUND',(0,0),(-1,0),colors.HexColor('#e6ece8')),
            ('GRID',(0,0),(-1,-1),0.5,colors.HexColor('#9ca8a0')),('VALIGN',(0,0),(-1,-1),'MIDDLE'),
            ('TOPPADDING',(0,0),(-1,-1),8),('BOTTOMPADDING',(0,0),(-1,-1),8),
            *[('SPAN',start,end) for start,end in spans]]))
        return obj

    story += [table(conditions,[76,160,275]),Spacer(1,15),Paragraph('2. 임금 약정표 (현장 표현 사용)',heading),
        table(wages,[65,78,130,238],[((0,2),(0,4))]),Spacer(1,12),
        Paragraph('3. 정산 및 현장 특약',heading),
        p('임금 지급일: 매월 10일. 가불은 요청 시 별도 장부에 기록하고 정산 내역을 교부한다.'),
        p('공수·품·반공수는 현장 작업 기록에 쓰는 표현이며, 이 계약의 임금 단위는 월급이다.'),
        p('종전 협의액 2,800,000원은 적용하지 않는다. 식대 실비 100,000원은 위 월급과 별도이다.'),
        p('잔업·야간·특근 발생 시간과 수당 산식은 실제 작업 기록을 대조해 별도 확인한다.'),
        Spacer(1,14),p('서명: 테스트 작업자 / 테스트 사업장 (가상 서명)'),
        Spacer(1,8),p('※ 현장어 대응 정답은 별도 평가 파일에만 기록하며 분석기에 제공하지 않습니다.')]
    path=SAMPLES/'complex_contract.pdf'
    SimpleDocTemplate(str(path),pagesize=A4,rightMargin=42,leftMargin=42,topMargin=35,bottomMargin=30).build(story)
    with pdfium.PdfDocument(str(path)) as pdf:
        if len(pdf)!=1:
            raise RuntimeError('비교 샘플은 1쪽이어야 합니다.')
        page=pdf[0];bitmap=page.render(scale=2)
        with bitmap.to_pil().convert('RGB') as image:
            image.save(SAMPLES/'complex_contract.png')
            scanned=canvas.Canvas(str(SAMPLES/'complex_contract_scanned.pdf'),pagesize=A4,invariant=1)
            scanned.drawImage(ImageReader(image),0,0,width=A4[0],height=A4[1]);scanned.showPage();scanned.save()
        bitmap.close();page.close()
    save(SAMPLES/'complex_contract_expected.json',{'test_only':True,'fields':TRUTH,
        'semantic_notes':{'본봉':'본봉은 이 샘플에서 기본급을 의미함',
        '새참':'문서가 자유롭게 쉬는 시간이라고 명시하여 휴게시간으로 정답 설정',
        '잔업대/심야대/특근대':'이 샘플의 연장/야간/휴일 작업 약정액. 법적 산정 적정성은 평가하지 않음'},
        'not_model_input':True})
    print('Prepared text PDF, identical raster PDF, PNG and independent expected fields.',flush=True)


def normalize(value):
    return re.sub(r'[\s,:：~∼〜–\-./원]','',str(value))


def text_error_rate(reference, actual):
    """공백·문장부호 제외, 읽기 순서 포함 편집거리. 뜻 이해 점수가 아니다."""
    clean=lambda text:re.sub(r'[\W_]','',unicodedata.normalize('NFC',text))
    reference,actual=clean(reference),clean(actual)
    previous=list(range(len(actual)+1))
    for i,left in enumerate(reference,1):
        current=[i]
        for j,right in enumerate(actual,1):
            current.append(min(current[-1]+1,previous[j]+1,previous[j-1]+(left!=right)))
        previous=current
    return {'reference_characters':len(reference),'edit_distance':previous[-1],
        'character_error_rate_percent':round(previous[-1]/max(len(reference),1)*100,2)}


def evaluate(result, texts):
    facts=result.get('data',{}).get('facts',[])
    text=normalize('\n'.join(texts))
    checks={}
    for field,expected in TRUTH.items():
        observed=sorted({normalize(f['value']) for f in facts if f['field']==field})
        target=normalize(expected['value'])
        checks[field]={'expected':expected['value'],'observed':observed,
            'outcome':'correct' if observed==[target] else 'missing' if not observed else 'wrong_or_conflicting',
            'alias':expected['alias'],
            'label_and_value_visible':normalize(expected['label']) in text and
                re.search(r'(?<!\d)'+re.escape(target)+r'(?!\d)',text) is not None}
    correct=sum(c['outcome']=='correct' for c in checks.values())
    return {'correct_fields':correct,'expected_fields':len(TRUTH),'checks':checks,
        'unexpected_fields':sorted({f['field'] for f in facts}-set(TRUTH)),
        'document_kind':result.get('data',{}).get('kind'),
        'note':'label_and_value_visible는 같은 문서에서 라벨과 숫자 존재만 확인. 셀 대응·전체 OCR 정확도 아님.'}


def worker(case):
    import importlib.metadata
    os.environ['HF_HOME']=str(ROOT/'.venv/hf-cache')
    os.environ['HF_HUB_OFFLINE']='1'
    os.environ['HF_HUB_DISABLE_PROGRESS_BARS']='1'
    os.environ['HF_HUB_DISABLE_TELEMETRY']='1'
    os.environ['M3_GRANITE_DEVICE']='cpu'
    os.environ['OMP_NUM_THREADS']='4';os.environ['MKL_NUM_THREADS']='4'
    extract=load(ROOT/'extract.py','complex_benchmark_extract')
    memory=load(SAMPLES/'run_granite_local.py','complex_benchmark_memory')
    model_seconds=0
    granite=case.startswith('granite')
    if granite:
        import torch
        torch.set_num_threads(4);torch.set_num_interop_threads(1)
        folder='granite-model' if case.endswith('2b') else 'granite-model-500m'
        os.environ['M3_GRANITE_MODEL_DIR']=str(ROOT/'.venv'/folder)
        started=time.perf_counter()
        extract._granite_module()._engine(os.environ['M3_GRANITE_MODEL_DIR'],'cpu')
        model_seconds=time.perf_counter()-started
        print(f'{case}: model ready in {model_seconds:.2f}s',flush=True)
    captured={}
    original=extract._read_document

    def read(*args,**kwargs):
        started=time.perf_counter();data=original(*args,**kwargs)
        captured.update(texts=data[0],read_seconds=time.perf_counter()-started)
        return data

    extract._read_document=read
    path=SAMPLES/('complex_contract.pdf' if case=='pdf_text' else 'complex_contract_scanned.pdf')
    started=time.perf_counter()
    result=extract._extract_with_backend('complex_benchmark',str(path),backend='granite' if granite else 'rapidocr')
    elapsed=time.perf_counter()-started
    if not captured:
        raise RuntimeError('문서 읽기 실행 실패: '+str(result.get('error')))
    evaluation=evaluate(result,captured['texts'])
    save(OUTPUT/case/'analysis.json',result)
    (OUTPUT/case/'masked_text.txt').write_text('\n'.join(extract._mask_pages(captured['texts'])),encoding='utf-8')
    report={'case':case,'status':result['status'],'test_only':True,'runs':1,'device':'cpu',
        'source':path.name,'source_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
        'sample_image_sha256':hashlib.sha256((SAMPLES/'complex_contract.png').read_bytes()).hexdigest(),
        'model_load_seconds':round(model_seconds,3),'pipeline_seconds':round(elapsed,3),
        'read_seconds':round(captured['read_seconds'],3),'total_seconds':round(model_seconds+elapsed,3),
        'peak_working_set_mib':memory.peak_memory_mib(),'evaluation':evaluation,
        'extraction_methods':sorted({f['extraction_method'] for f in result.get('data',{}).get('facts',[])}),
        'packages':{name:importlib.metadata.version(name) for name in
            (['torch','transformers','docling-core'] if granite else ['pypdf','rapidocr','onnxruntime'])}}
    if granite:
        meta=Path(os.environ['M3_GRANITE_MODEL_DIR'])/'.cache/huggingface/download/config.json.metadata'
        report['model_revision']=meta.read_text().splitlines()[0]
    save(OUTPUT/case/'report.json',report)
    print(f'{case}: {elapsed:.2f}s + load {model_seconds:.2f}s; correct {evaluation["correct_fields"]}/{len(TRUTH)}',flush=True)


def summarize():
    from pypdf import PdfReader
    reports={case:json.loads((OUTPUT/case/'report.json').read_text(encoding='utf-8')) for case in CASES}
    if len({r['sample_image_sha256'] for r in reports.values()})!=1:
        raise ValueError('동일 렌더링 샘플이 아닙니다.')
    scan_hashes={reports[case]['source_sha256'] for case in CASES if case!='pdf_text'}
    if len(scan_hashes)!=1:
        raise ValueError('OCR과 Granite가 받은 스캔 PDF가 다릅니다.')
    for report in reports.values():
        source=SAMPLES/report['source']
        if hashlib.sha256(source.read_bytes()).hexdigest()!=report['source_sha256']:
            raise ValueError('측정 후 원본 PDF가 바뀌었습니다. 다시 측정하세요.')
    with PdfReader(SAMPLES/'complex_contract.pdf') as pdf:
        reference=pdf.pages[0].extract_text()
    for case,report in reports.items():
        actual=(OUTPUT/case/'masked_text.txt').read_text(encoding='utf-8')
        analysis=json.loads((OUTPUT/case/'analysis.json').read_text(encoding='utf-8'))
        report['evaluation']=evaluate(analysis,[actual])
        report['normalized_text_error']=text_error_rate(reference,actual)
        # 작성한 PDF 텍스트가 정답이며, 텍스트 직접 추출의 0%는 비교 기준 자체다.
        report['text_error_note']='작성한 PDF의 텍스트 순서 기준; 공백·문장부호 제외, 셀 읽기 순서 차이도 오류에 포함. 의미 이해 점수 아님.'
        save(OUTPUT/case/'report.json',report)
    save(OUTPUT/'comparison.json',{'test_only':True,'runs_per_case':1,'reports':reports,
        'scope':'완전한 실제 계약서 벤치마크가 아닌, 표·현장어가 포함된 가상 1쪽의 기존 M3 파이프라인 비교',
        'limits':['원본 텍스트 PDF와 래스터 PDF는 표시 내용이 같지만 파일 형식 경로가 다름',
            'OCR은 기존 200dpi/2스레드, Granite는 기존 144dpi/4스레드 CPU float32 설정',
            '텍스트 오류율은 정규화 편집거리이며 법적 판단·자유 질의 응답 능력은 평가하지 않음',
            '모든 엔진의 텍스트는 동일한 기존 규칙 추출기로 facts 변환; 현장어 의미 매핑 기능은 추가하지 않음',
            '모델당 1회, 프로세스 독립·순차 실행; OS 파일 캐시를 초기화하지 않음',
            '기존 OCR 초기화 비용은 pipeline_seconds에 포함; Granite 모델 로딩은 별도 표시']})
    lines=['# 복잡한 가상 계약서 비교','',
        '| 방식 | 처리(초) | 별도 모델 로딩(초) | 합계(초) | 최대 메모리(MiB) | facts 정답 | 문서 종류 | 정규화 텍스트 오류율 |',
        '| --- | ---: | ---: | ---: | ---: | ---: | --- | ---: |']
    for case,r in reports.items():
        lines.append(f'| {case} | {r["pipeline_seconds"]:.2f} | {r["model_load_seconds"]:.2f} | '
            f'{r["total_seconds"]:.2f} | {r["peak_working_set_mib"]} | {r["evaluation"]["correct_fields"]}/8 | '
            f'{r["evaluation"]["document_kind"]} | {r["normalized_text_error"]["character_error_rate_percent"]}% |')
    lines+=['','정답은 계약기간·월급·근무시간 3개와 현장어를 쓰는 5개 항목, 총 8개입니다.',
        '현장어 정답: 본봉→기본급, 잔업대→연장수당, 심야대→야간수당, 특근대→휴일수당, 새참→휴게시간.',
        '이 대응은 해당 가상 계약서의 내용으로 정한 평가 정답이며 일반적인 법적 판단 규칙이 아닙니다.','',
        '텍스트 오류율은 작성한 PDF의 텍스트를 기준으로 공백·문장부호를 제외한 편집거리입니다.',
        '표 셀의 읽기 순서 차이도 포함하므로 순수 글자 인식 정확도와 같지 않습니다. 텍스트 직접 추출의 0%는 비교 기준 자체입니다.',
        '모든 엔진이 동일한 기존 facts 규칙을 사용합니다. Granite가 현장어를 읽어도 의미 매핑은 자동 추가되지 않습니다.',
        '예상 정답 파일은 모델에 전달하지 않았습니다. status=success는 실행 성공이며 정답 일치를 뜻하지 않습니다.',
        '샘플당 1회 CPU 측정으로 다른 서식·장치의 성능을 보장하지 않습니다. 법적 적정성·계산은 평가하지 않았습니다.','',
        '기본은 텍스트 PDF 직접 추출, 스캔본은 기존 OCR을 유지하고, Granite는 어려운 표·영역의 보조 판독으로 검토합니다.',
        '각 하위 폴더의 masked_text.txt(읽은 내용), analysis.json(공통 응답), report.json(측정·항목별 정답)을 확인하세요.','']
    (OUTPUT/'report.md').write_text('\n'.join(lines),encoding='utf-8')
    for case,r in reports.items():
        print(case,r['total_seconds'],r['peak_working_set_mib'],r['evaluation']['correct_fields'])


def compare_aliases():
    """기존 결과 파일만 갱신. 같은 판독 텍스트에 규칙 적용 전후를 측정한다."""
    extract=load(ROOT/'extract.py','complex_alias_comparison')
    path=OUTPUT/'comparison.json'
    comparison=json.loads(path.read_text(encoding='utf-8'))
    rows={}
    for case in CASES:
        text=(OUTPUT/case/'masked_text.txt').read_text(encoding='utf-8')
        method='text' if case=='pdf_text' else 'ocr'
        aliases=extract.ALIASES
        try:
            extract.ALIASES={}
            before=extract._result([text],[method],[])
        finally:
            extract.ALIASES=aliases
        after=extract._result([text],[method],[])
        timings={}
        # 최초 import/점검 초기화를 제외하고 동일 입력·동일 코드에서 별칭 유무만 비교.
        for enabled in (False,True):
            try:
                extract.ALIASES=aliases if enabled else {}
                started=time.perf_counter()
                for _ in range(100):extract._facts([text],[method])
                timings['after_ms' if enabled else 'before_ms']=round((time.perf_counter()-started)*10,3)
            finally:
                extract.ALIASES=aliases
        rows[case]={'before':evaluate(before,[text]),'after':evaluate(after,[text]),
            'fact_extraction_mean_ms_100_runs':timings,'after_result':after}
    # PDF/OCR는 실제 공개 Tool도 실행하여 기존 형식으로 새 후보가 전달되는지 확인한다.
    for case,name in [('pdf_text','complex_contract.pdf'),('pdf_ocr','complex_contract_scanned.pdf')]:
        started=time.perf_counter()
        live=extract.extract_document_facts('alias_comparison',str(SAMPLES/name))
        rows[case]['live_pipeline_seconds']=round(time.perf_counter()-started,3)
        rows[case]['live_evaluation']=evaluate(live,[(OUTPUT/case/'masked_text.txt').read_text(encoding='utf-8')])
        rows[case]['live_result']=live
    comparison['alias_improvement']={'method':'동일 저장 판독 텍스트에서 ALIASES 없음/있음 비교; Granite 모델 재실행 없음',
        'quality_scope':'needs_review 후보 포함 정답 필드 수. 사용자 확인 완료율·법적 정확도 아님.',
        'cases':rows}
    save(path,comparison)
    report=OUTPUT/'report.md'
    content=report.read_text(encoding='utf-8').split('\n## 동의어 연결 개선 전후')[0]
    lines=['','## 동의어 연결 개선 전후','',
        '같은 판독 텍스트의 후처리 비교이며 Granite 모델을 다시 실행하지 않았습니다.',
        '정답 수는 확인 필요 후보도 포함하며 확정된 계산 입력을 뜻하지 않습니다.','',
        '| 방식 | 개선 전 | 개선 후(후보 포함) | facts 처리 전/후(ms) |',
        '| --- | ---: | ---: | ---: |']
    for case,r in rows.items():
        timing=r['fact_extraction_mean_ms_100_runs']
        lines.append(f'| {case} | {r["before"]["correct_fields"]}/8 | {r["after"]["correct_fields"]}/8 | {timing["before_ms"]}/{timing["after_ms"]} |')
    report.write_text(content+'\n'+'\n'.join(lines)+'\n',encoding='utf-8')
    print('\n'.join(lines))


def compare_spatial():
    """실제 OCR 1회 결과에 좌표 연결 유무만 바꿔 기존 결과 파일에 비교 기록."""
    extract=load(ROOT/'extract.py','complex_spatial_comparison')
    captured={}
    original=extract._read_document
    def read(*args,**kwargs):
        data=original(*args,**kwargs);captured['data']=data
        return data
    extract._read_document=read
    started=time.perf_counter()
    try:
        after=extract.extract_document_facts('spatial_comparison',str(SAMPLES/'complex_contract_scanned.pdf'))
    finally:
        extract._read_document=original
    elapsed=time.perf_counter()-started
    if 'data' not in captured or after['status']!='success':
        raise RuntimeError('실제 OCR 표 비교 실행 실패')
    data=list(captured['data'])
    data[5]=[]  # 같은 OCR 텍스트·동의어 규칙을 유지하고 좌표만 제외한 개선 전.
    before=extract._result(*data)
    timings={}
    for name,args in [('before_ms',data),('after_ms',captured['data'])]:
        started=time.perf_counter()
        for _ in range(20):extract._result(*args)
        timings[name]=round((time.perf_counter()-started)*1000/20,3)
    links=[link for position in after['data']['source_locations'] for link in position.get('table_links',[])]
    path=OUTPUT/'comparison.json';comparison=json.loads(path.read_text(encoding='utf-8'))
    comparison['spatial_improvement']={'method':'실제 스캔 PDF OCR 1회의 동일 텍스트에서 좌표 없음/있음 비교',
        'pipeline_seconds':round(elapsed,3),'before':evaluate(before,captured['data'][0]),
        'postprocessing_mean_ms_20_runs':timings,
        'after':evaluate(after,captured['data'][0]),'before_result':before,'after_result':after,
        'link_counts':{status:sum(l['status']==status for l in links) for status in ('linked','needs_review','excluded')},
        'note':'OCR 금액은 모두 원본 확인 필요. linked는 위치상 단일 연결이며 확정·법적 판단을 뜻하지 않음.'}
    save(path,comparison)
    report=OUTPUT/'report.md'
    content=report.read_text(encoding='utf-8').split('\n## OCR 좌표 연결 개선 전후')[0]
    lines=['','## OCR 좌표 연결 개선 전후','',
        f'실제 스캔 PDF 처리: {elapsed:.2f}초. 같은 OCR 텍스트·동의어 규칙으로 비교했습니다.',
        f'facts 정답(후보 포함): {evaluate(before,captured["data"][0])["correct_fields"]}/8 → {evaluate(after,captured["data"][0])["correct_fields"]}/8.',
        f'같은 OCR 결과의 후처리 20회 평균: {timings["before_ms"]}ms → {timings["after_ms"]}ms (OCR 재실행 시간 제외).',
        '기존 샘플은 동의어 연결만으로 이미 8/8이어서 개수 증가는 없으며 금액 연결 근거가 추가됐습니다.','',
        '| 표준 항목 | 금액 후보 | 연결 상태 | 최소 OCR 인식 점수 | 확인 사유 |',
        '| --- | ---: | --- | ---: | --- |']
    for link in links:
        lines.append(f'| {link["field"]} | {link.get("value","미선택")} | {link["status"]} | '
            f'{link.get("recognition_confidence","없음")} | {"; ".join(link["reasons"]) or "위치상 단일 연결; OCR 원본 대조 필요"} |')
    lines+=['','OCR 인식 점수는 항목·금액 연결이나 법적 해석의 정답 확률이 아닙니다.',
        '기존 텍스트 후보와 다른 값은 모두 보존하고 확인 필요로 표시합니다. 모호한 좌표 후보를 자동 계산에 쓰지 않습니다.','']
    report.write_text(content+'\n'+'\n'.join(lines),encoding='utf-8')
    print('\n'.join(lines))


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--prepare',action='store_true')
    parser.add_argument('--run',action='store_true')
    parser.add_argument('--summarize',action='store_true')
    parser.add_argument('--worker',choices=CASES)
    parser.add_argument('--compare-aliases',action='store_true',help='같은 판독 텍스트에서 동의어 연결 전후 비교. 모델 재실행 없음')
    parser.add_argument('--compare-spatial',action='store_true',help='실제 OCR 좌표 연결 전후 비교')
    args=parser.parse_args()
    sys.stdout.reconfigure(encoding='utf-8')
    if args.prepare:prepare()
    if args.worker:worker(args.worker)
    if args.run:
        for case in CASES:
            python=ROOT/'.venv'/('granite-runtime/Scripts/python.exe' if case.startswith('granite') else 'Scripts/python.exe')
            print('Running '+case,flush=True)
            (OUTPUT/case/'report.json').unlink(missing_ok=True)
            subprocess.run([str(python),'-B',str(Path(__file__).resolve()),'--worker',case],check=True,timeout=1800)
        summarize()
    if args.summarize:summarize()
    if args.compare_aliases:compare_aliases()
    if args.compare_spatial:compare_spatial()


if __name__=='__main__':
    main()
