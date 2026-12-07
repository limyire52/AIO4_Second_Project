"""로컬 Granite 가중치로 가상 계약서 샘플만 실행하고 시간·마스킹을 검사한다."""
import argparse
import ctypes
import importlib.metadata
import importlib.util
import json
import os
import sys
import time
from pathlib import Path

SAMPLES=Path(__file__).resolve().parent
ROOT=SAMPLES.parent
REVISION='1188de9c73d1944d15bbd03ea8691fffe9d1ac09'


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
    args=parser.parse_args()
    if not 1<=args.threads<=16:
        parser.error('--threads는 1~16이어야 합니다.')
    sys.stdout.reconfigure(encoding='utf-8')
    os.environ.setdefault('M3_GRANITE_MODEL_DIR',str(ROOT/'.venv'/'granite-model'))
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
    output=SAMPLES/'results'/'granite_local'
    output.mkdir(parents=True,exist_ok=True)
    metadata=Path(os.environ['M3_GRANITE_MODEL_DIR'])/'.cache/huggingface/download/config.json.metadata'
    actual_revision=metadata.read_text(encoding='utf-8').splitlines()[0] if metadata.is_file() else None
    report=dict(model_id=backend.MODEL_ID,downloaded_revision=actual_revision,expected_revision=REVISION,device=os.environ['M3_GRANITE_DEVICE'],
        threads=args.threads,model_load_seconds=round(load_seconds,2),test_only=True,remote_inference=False,
        packages={name:importlib.metadata.version(name) for name in ['torch','torchvision','transformers','docling-core']},cases=[])
    success=True
    for suffix in (['png','pdf'] if args.sample=='both' else [args.sample]):
        print('Analyzing dummy contract '+suffix+' ...',flush=True)
        started=time.perf_counter()
        result=extract._extract_with_backend('granite_sample_'+suffix,str(SAMPLES/('privacy_contract.'+suffix)),backend='granite')
        seconds=time.perf_counter()-started
        payload=json.dumps(result,ensure_ascii=False,indent=2)
        salary=any(f['field']=='monthly_salary' and f['value']=='2500000' for f in result.get('data',{}).get('facts',[]))
        private=['홍길동','900101-1234567','010-1234-5678'] if suffix=='png' else [
            '박가상','김샘플','900101-1234567','010-0000-0000','contract.worker@example.com','000000000001','가상시 테스트구 샘플로 101']
        masked=not any(value in payload for value in private)
        passed=result['status']=='success' and salary and masked
        success=success and passed
        # 마스킹 확인에 실패하면 분석 원문을 저장하지 않는다.
        if masked:
            (output/(suffix+'_analysis.json')).write_text(payload+'\n',encoding='utf-8')
        case=dict(sample='privacy_contract.'+suffix,status=result['status'],elapsed_seconds=round(seconds,2),
                  expected_salary_found=salary,sample_privacy_values_absent=masked,
                  peak_working_set_mib=peak_memory_mib(),passed=passed)
        report['cases'].append(case)
        (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        print(f'{suffix}: {"PASS" if passed else "CHECK"} | {seconds:.1f}s | status={result["status"]} | salary={salary} | masked={masked}',flush=True)
    print('Report: '+str(output/'report.json'),flush=True)
    return 0 if success else 1


if __name__=='__main__':
    raise SystemExit(main())
