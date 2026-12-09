"""로컬 Granite 가중치로 가상 계약서 샘플만 실행하고 시간·마스킹을 검사한다."""
import argparse
import ctypes
import hashlib
from datetime import datetime, timezone
import importlib.metadata
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

SAMPLES=Path(__file__).resolve().parent
ROOT=SAMPLES.parent
REVISION='1188de9c73d1944d15bbd03ea8691fffe9d1ac09'
REVISION_500M='5c755096c2bda47ca448794fb842f758dd959a58'


def summarize_comparison(output):
    """독립 프로세스로 측정한 동일 샘플을 비교한다. 전체 OCR 정확도 평가는 아니다."""
    reports={size:json.loads((output/size/'report.json').read_text(encoding='utf-8')) for size in ('2b','500m')}
    left,right=(reports[size] for size in ('2b','500m'))
    a,b=left['cases'][0],right['cases'][0]
    documents={size:json.loads((output/size/'png_analysis.json').read_text(encoding='utf-8')) for size in reports}
    if (a['sample_sha256']!=b['sample_sha256'] or left['threads']!=right['threads']
            or left['packages']!=right['packages'] or left['device']!=right['device']):
        raise ValueError('동일 샘플·스레드·패키지·장치 조건이 아닙니다.')
    result={'test_only':True,'runs_per_model':1,'sample_sha256':a['sample_sha256'],
        'method':'순차 독립 프로세스, CPU float32, 전체 페이지 <doclang>, greedy, max_new_tokens=16384',
        'accuracy_scope':'월급·근무시간·휴게시간 3개 정답 필드의 정확 일치. 전체 OCR·다양한 계약서 정확도 아님.',
        'memory_scope':'프로세스 수명 전체 PeakWorkingSetSize (모델 로딩·추론 포함), 시스템 전체 메모리 아님.',
        'inference_speedup_500m':round(a['elapsed_seconds']/b['elapsed_seconds'],2),
        'peak_memory_reduction_percent':round((1-b['peak_working_set_mib']/a['peak_working_set_mib'])*100,1),
        'observations':{size:{'document_kind':doc['data']['kind'],
            'facts':[{key:fact[key] for key in ('field','value','unit')} for fact in doc['data']['facts']]}
            for size,doc in documents.items()},
        'models':reports}
    (output/'comparison.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    print(json.dumps({key:value for key,value in result.items() if key!='models'},ensure_ascii=False,indent=2))
    return result


def compare_models(threads):
    output=SAMPLES/'results'/'granite_comparison'
    for size in ('2b','500m'):
        environment=os.environ.copy()
        environment.pop('M3_GRANITE_MODEL_DIR',None)
        environment['M3_GRANITE_DEVICE']='cpu'
        report_path=output/size/'report.json'
        report_path.unlink(missing_ok=True)
        completed=subprocess.run([sys.executable,'-B',str(Path(__file__).resolve()),'--model-size',size,
            '--sample','png','--threads',str(threads),'--output',str(output/size)],
            env=environment,check=False,timeout=1200)
        # 정답 미일치의 종료 코드 1도 유효한 비교 결과다. 실행 실패와는 구분한다.
        if completed.returncode not in (0,1) or not report_path.is_file():
            raise RuntimeError(size+' 측정 실행 실패')
    summarize_comparison(output)


def peak_memory_mib():
    if os.name!='nt':
        return None
    class Counters(ctypes.Structure):
        _fields_=[('cb',ctypes.c_ulong),('PageFaultCount',ctypes.c_ulong)]+[
            (key,ctypes.c_size_t) for key in ('PeakWorkingSetSize','WorkingSetSize','QuotaPeakPagedPoolUsage',
             'QuotaPagedPoolUsage','QuotaPeakNonPagedPoolUsage','QuotaNonPagedPoolUsage','PagefileUsage','PeakPagefileUsage','PrivateUsage')]
    counters=Counters();counters.cb=ctypes.sizeof(counters)
    kernel=ctypes.windll.kernel32
    kernel.GetCurrentProcess.restype=ctypes.c_void_p
    ctypes.windll.psapi.GetProcessMemoryInfo.argtypes=[ctypes.c_void_p,ctypes.POINTER(Counters),ctypes.c_ulong]
    if not ctypes.windll.psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(),ctypes.byref(counters),counters.cb):
        return None
    return round(counters.PeakWorkingSetSize/2**20,1)


def main():
    parser=argparse.ArgumentParser(description='실제 로컬 Granite 샘플 추론')
    parser.add_argument('--sample',choices=['png','pdf','both'],default='png')
    parser.add_argument('--threads',type=int,default=4)
    parser.add_argument('--model-size',choices=['2b','500m'],default='2b')
    parser.add_argument('--output',type=Path,default=None)
    parser.add_argument('--compare',action='store_true',help='2B·500M을 독립 프로세스로 순차 비교 (가중치 사전 준비 필요)')
    args=parser.parse_args()
    if not 1<=args.threads<=16:
        parser.error('--threads는 1~16이어야 합니다.')
    sys.stdout.reconfigure(encoding='utf-8')
    if args.compare:
        compare_models(args.threads)
        return 0
    model_folder='granite-model' if args.model_size=='2b' else 'granite-model-500m'
    os.environ.setdefault('M3_GRANITE_MODEL_DIR',str(ROOT/'.venv'/model_folder))
    os.environ.setdefault('M3_GRANITE_DEVICE','cpu')
    os.environ['M3_OCR_BACKEND']='granite'
    os.environ['HF_HOME']=str(ROOT/'.venv'/'hf-cache')
    os.environ['HF_HUB_OFFLINE']='1'
    os.environ['HF_HUB_DISABLE_PROGRESS_BARS']='1'
    os.environ['HF_HUB_DISABLE_TELEMETRY']='1'
    os.environ['OMP_NUM_THREADS']=str(args.threads)
    os.environ['MKL_NUM_THREADS']=str(args.threads)
    import torch
    torch.set_num_threads(args.threads)
    torch.set_num_interop_threads(1)
    spec=importlib.util.spec_from_file_location('m3_granite_live_extract',ROOT/'extract.py')
    extract=importlib.util.module_from_spec(spec);spec.loader.exec_module(extract)
    backend=extract._granite_module()
    started=time.perf_counter()
    print('Loading local Granite model on '+os.environ['M3_GRANITE_DEVICE']+' ...',flush=True)
    backend._engine(os.environ['M3_GRANITE_MODEL_DIR'],os.environ['M3_GRANITE_DEVICE'])
    load_seconds=time.perf_counter()-started
    print(f'Model loaded: {load_seconds:.1f}s | peak RAM {peak_memory_mib()} MiB',flush=True)
    output=(args.output or SAMPLES/'results'/'granite_local').resolve()
    if not output.is_relative_to(ROOT.resolve()):
        parser.error('--output은 3_analytics 내부여야 합니다.')
    output.mkdir(parents=True,exist_ok=True)
    metadata=Path(os.environ['M3_GRANITE_MODEL_DIR'])/'.cache/huggingface/download/config.json.metadata'
    actual_revision=metadata.read_text(encoding='utf-8').splitlines()[0] if metadata.is_file() else None
    report=dict(model_id='ibm-granite/granite-docling-v2-'+args.model_size,downloaded_revision=actual_revision,
        expected_revision=REVISION if args.model_size=='2b' else REVISION_500M,device=os.environ['M3_GRANITE_DEVICE'],
        threads=args.threads,measured_at_utc=datetime.now(timezone.utc).isoformat(),
        model_load_seconds=round(load_seconds,2),test_only=True,remote_inference=False,
        packages={name:importlib.metadata.version(name) for name in ['torch','torchvision','transformers','docling-core']},cases=[])
    success=True
    for suffix in (['png','pdf'] if args.sample=='both' else [args.sample]):
        print('Analyzing dummy contract '+suffix+' ...',flush=True)
        started=time.perf_counter()
        result=extract._extract_with_backend('granite_sample_'+suffix,str(SAMPLES/('privacy_contract.'+suffix)),backend='granite')
        seconds=time.perf_counter()-started
        payload=json.dumps(result,ensure_ascii=False,indent=2)
        facts=result.get('data',{}).get('facts',[])
        salary=any(f['field']=='monthly_salary' and f['value']=='2500000' for f in facts)
        expected={'monthly_salary':'2500000','work_hours':'09:00~18:00','break_time':'12:00~13:00'} if suffix=='png' else {'monthly_salary':'2500000'}
        checks={field: sorted(set(f['value'] for f in facts if f['field']==field))==[value] for field,value in expected.items()}
        private=['홍길동','900101-1234567','010-1234-5678'] if suffix=='png' else [
            '박가상','김샘플','900101-1234567','010-0000-0000','contract.worker@example.com','000000000001','가상시 테스트구 샘플로 101']
        masked=not any(value in payload for value in private)
        passed=result['status']=='success' and all(checks.values()) and masked
        success=success and passed
        # 마스킹 확인에 실패하면 분석 원문을 저장하지 않는다.
        if masked:
            (output/(suffix+'_analysis.json')).write_text(payload+'\n',encoding='utf-8')
        case=dict(sample='privacy_contract.'+suffix,status=result['status'],elapsed_seconds=round(seconds,2),
                  sample_sha256=hashlib.sha256((SAMPLES/('privacy_contract.'+suffix)).read_bytes()).hexdigest(),
                  field_checks=checks,correct_fields=sum(checks.values()),expected_fields=len(checks),
                  expected_salary_found=salary,sample_privacy_values_absent=masked,
                  peak_working_set_mib=peak_memory_mib(),passed=passed)
        report['cases'].append(case)
        (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        print(f'{suffix}: {"PASS" if passed else "CHECK"} | {seconds:.1f}s | status={result["status"]} | salary={salary} | masked={masked}',flush=True)
    print('Report: '+str(output/'report.json'),flush=True)
    return 0 if success else 1


if __name__=='__main__':
    raise SystemExit(main())
