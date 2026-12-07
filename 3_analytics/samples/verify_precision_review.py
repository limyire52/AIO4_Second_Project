"""실제 저장된 샘플 결과와 명시적 변경 시나리오를 비교한다. 모델 재실행 없음."""
from copy import deepcopy
import importlib.util
import json
from pathlib import Path
import sys

SAMPLES=Path(__file__).resolve().parent


def main():
    spec=importlib.util.spec_from_file_location('m3_precision_demo_review',SAMPLES.parent/'document_check.py')
    review=importlib.util.module_from_spec(spec);spec.loader.exec_module(review)
    basic=json.loads((SAMPLES/'results/document_formats/png_analysis.json').read_text(encoding='utf-8'))
    precise=json.loads((SAMPLES/'results/granite_local/png_analysis.json').read_text(encoding='utf-8'))
    original=deepcopy(basic)
    actual=review.compare_results(basic,precise,[1])
    altered=deepcopy(precise)
    salary=next(f for f in altered['data']['facts'] if f['field']=='monthly_salary')
    salary.update(value='2600000',raw_text='[테스트 변경값] 월급 2600000원')
    changed=review.compare_results(basic,altered,[1])
    if changed['counts']['different']!=1 or basic!=original:
        raise RuntimeError('차이 검출 또는 기본 결과 보존 검증에 실패했습니다.')
    if any(r['selected_value'] is not None for r in changed['rows']):
        raise RuntimeError('자동 값 선택이 발생했습니다.')
    suggestion=review.suggest_precision(['근로계약서 월급 2500000원\n월급 2600000원'],['text'],[],[
        {'field':'monthly_salary','value':'2500000','unit':'원/월','page':1},
        {'field':'monthly_salary','value':'2600000','unit':'원/월','page':1}],'image',[])
    if not suggestion['recommended'] or suggestion['automatic_execution']:
        raise RuntimeError('정밀 분석 제안 검증에 실패했습니다.')
    result=dict(test_only=True,model_called=False,
        note='실제 저장된 동일 PNG 샘플의 두 엔진 결과와 별도의 테스트 변경값을 사용합니다.',
        saved_actual_comparison=actual,synthetic_changed_value_comparison=changed,synthetic_suggestion=suggestion)
    output=SAMPLES/'results/precision'
    output.mkdir(parents=True,exist_ok=True)
    (output/'review_demo.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print('정밀 분석 제안: PASS | 자동 실행 없음')
    print('기본값 2500000원 / 테스트 변경값 2600000원: PASS | 차이 1개 | 자동 덮어쓰기 없음')
    print('결과: '+str(output/'review_demo.json'))


if __name__=='__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    main()
