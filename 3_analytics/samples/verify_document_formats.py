"""가상 샘플 JPG·PNG·DOCX를 공개 Tool로 분석하고 마스킹·수치를 검증한다."""
import importlib.util
import json
import sys
from pathlib import Path

SAMPLES=Path(__file__).resolve().parent


def main():
    spec=importlib.util.spec_from_file_location('m3_format_demo',SAMPLES.parent/'extract.py')
    extract=importlib.util.module_from_spec(spec);spec.loader.exec_module(extract)
    output=SAMPLES/'results'/'document_formats'
    output.mkdir(parents=True,exist_ok=True)
    for suffix in ('png','jpg','docx'):
        result=extract.extract_document_facts('demo_'+suffix,str(SAMPLES/('privacy_contract.'+suffix)))
        if result['status']!='success':
            raise RuntimeError(f'{suffix}: 분석 실패. 설치·모델·추가 확인 항목을 확인하세요.')
        facts=result['data']['facts']
        if not any(f['field']=='monthly_salary' and f['value']=='2500000' for f in facts):
            raise RuntimeError(f'{suffix}: 예상 월급을 추출하지 못했습니다.')
        payload=json.dumps(result,ensure_ascii=False,indent=2)
        if any(v in payload for v in ('홍길동','900101-1234567','010-1234-5678')):
            raise RuntimeError(f'{suffix}: 샘플 개인정보 마스킹 확인 실패')
        (output/f'{suffix}_analysis.json').write_text(payload+'\n',encoding='utf-8')
        print(f'{suffix}: PASS | 월급 2500000원 | 샘플 개인정보 마스킹 | {result["data"]["reader_backend"]}')
    print(f'결과 폴더: {output}')


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()
