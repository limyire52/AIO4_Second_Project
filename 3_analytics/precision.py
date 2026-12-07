"""정밀 분석 Tool·별도 실행·잠금·시간 제한. 기본 결과를 덮어쓰지 않는다."""
import argparse
from contextlib import contextmanager, redirect_stdout
from copy import deepcopy
from functools import lru_cache
import hashlib
import importlib.util
import io
import json
import logging
import os
from pathlib import Path
import signal
import subprocess
import sys

from pydantic import BaseModel, ConfigDict, Field, StrictInt, ValidationError

ROOT=Path(__file__).resolve().parent

# ── 실행 설정·잠금·프로세스 수명 ──


class PrecisionBusyError(RuntimeError):
    pass


def configuration():
    local=ROOT/'.venv'/'granite-runtime'/('Scripts/python.exe' if os.name=='nt' else 'bin/python')
    return dict(enabled=os.environ.get('M3_PRECISION_ENABLED','0')=='1',
                python=Path(os.environ.get('M3_PRECISION_PYTHON',str(local if local.is_file() else sys.executable))),
                model_dir=Path(os.environ.get('M3_GRANITE_MODEL_DIR',str(ROOT/'.venv'/'granite-model'))),
                work_dir=Path(os.environ.get('M3_PRECISION_WORK_DIR',str(ROOT/'.venv'/'precision-work'))))


@contextmanager
def exclusive_job(work_dir):
    """같은 잠금 경로를 쓰는 프로세스끼리 한 번에 하나만 실행한다."""
    work_dir.mkdir(parents=True,exist_ok=True)
    with (work_dir/'granite.lock').open('a+b') as lock:
        if lock.seek(0,2)==0:
            lock.write(b'0');lock.flush()
        lock.seek(0)
        try:
            if os.name=='nt':
                import msvcrt
                msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
            else:
                import fcntl
                fcntl.flock(lock.fileno(),fcntl.LOCK_EX|fcntl.LOCK_NB)
        except OSError:
            raise PrecisionBusyError('같은 작업 슬롯에서 정밀 분석이 실행 중입니다.') from None
        try:
            yield
        finally:
            lock.seek(0)
            if os.name=='nt':
                msvcrt.locking(lock.fileno(),msvcrt.LK_UNLCK,1)
            else:
                fcntl.flock(lock.fileno(),fcntl.LOCK_UN)


def _terminate_tree(process):
    if process.poll() is not None:
        return
    if os.name=='nt':
        subprocess.run(['taskkill','/PID',str(process.pid),'/T','/F'],capture_output=True,timeout=10)
    else:
        try:
            os.killpg(process.pid,signal.SIGKILL)
        except ProcessLookupError:
            return
    if process.poll() is None:
        process.kill()


def run_worker(path,pages,timeout_seconds,config):
    env=os.environ.copy()
    env.update(M3_GRANITE_MODEL_DIR=str(config['model_dir']),HF_HUB_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1',
               HF_HOME=str(ROOT/'.venv'/'hf-cache'),HF_HUB_DISABLE_PROGRESS_BARS='1',
               OMP_NUM_THREADS='4',MKL_NUM_THREADS='4',PYTHONIOENCODING='utf-8')
    command=[str(config['python']),'-X','utf8','-B',str(ROOT/'precision.py'),'--worker',str(path),
             '--pages',','.join(map(str,pages))]
    with exclusive_job(config['work_dir']):
        with subprocess.Popen(command,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True,encoding='utf-8',
                              errors='replace',env=env,start_new_session=os.name!='nt') as process:
            try:
                stdout,_=process.communicate(timeout=timeout_seconds)
            except subprocess.TimeoutExpired:
                _terminate_tree(process)
                process.communicate(timeout=10)
                raise TimeoutError('정밀 분석 시간 제한에 도달했습니다.') from None
            except BaseException:
                _terminate_tree(process)
                process.communicate(timeout=10)
                raise
        # 제3자 라이브러리의 stderr는 원문을 포함할 수 있어 응답·로그로 복제하지 않는다.
        result=json.loads(stdout)
        if not isinstance(result,dict) or result.get('status') not in {'success','empty','missing_input','error'}:
            raise ValueError('정밀 분석 작업 응답 형식이 다릅니다.')
        return result

# ── Tool·결과 비교·CLI ──
logger=logging.getLogger(__name__)
MAX_PRECISION_PAGES=3


class Input(BaseModel):
    model_config=ConfigDict(strict=True)
    file_id:str=Field(min_length=1,max_length=200)
    file_path:str|None=None
    pages:list[StrictInt]|None=Field(default=None,max_length=MAX_PRECISION_PAGES)
    timeout_seconds:StrictInt=Field(default=600,ge=1,le=1800)


@lru_cache(maxsize=3)
def _module(name):
    spec=importlib.util.spec_from_file_location('m3_precision_'+name,ROOT/(name+'.py'))
    module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
    return module


def _response(status,data=None,missing=None,error=None):
    return _module('extract').Response(status=status,data=data or {},missing_inputs=missing or [],error=error).model_dump()


def _job(request,basic):
    config=configuration()
    data=dict(basic_result=deepcopy(basic),precision_result=None,comparison=None,automatic_overwrite=False,
              precision_state='not_started',legal_judgment_performed=False)
    document=basic.get('data',{})
    if not document:
        return _response('error',data,error='기본 문서를 읽지 못해 정밀 분석을 시작하지 않았습니다.')
    if document.get('source_format')=='docx':
        data['precision_state']='conversion_required'
        return _response('missing_input',data,['PDF 또는 이미지로 변환한 파일과 새 file_id'],error=None)
    if not config['enabled']:
        data['precision_state']='disabled'
        return _response('missing_input',data,['서버 설정 M3_PRECISION_ENABLED=1'])
    if not config['python'].is_file() or not (config['model_dir']/'model.safetensors').is_file() or not (config['model_dir']/'config.json').is_file():
        data['precision_state']='unavailable'
        return _response('missing_input',data,['정밀 분석 Python 환경과 로컬 Granite 모델 설치·설정'])
    pages=request.pages
    if pages is None:
        pages=document.get('precision_suggestion',{}).get('target_pages') or list(range(1,document['pages']+1))
    if not pages or len(pages)>MAX_PRECISION_PAGES or len(set(pages))!=len(pages) or any(p<1 or p>document['pages'] for p in pages):
        data['precision_state']='page_selection_required'
        return _response('missing_input',data,['pages: 실제 쪽 번호를 중복 없이 1~3개 선택'])
    pages=sorted(pages)
    path=Path(request.file_path)
    fingerprint=hashlib.sha256(path.read_bytes()).hexdigest()
    try:
        precise=run_worker(path,pages,request.timeout_seconds,config)
    except PrecisionBusyError:
        data['precision_state']='busy'
        return _response('error',data,error='정밀 분석 슬롯이 사용 중입니다. 작업 대기열에서 재시도하세요.')
    except TimeoutError:
        data['precision_state']='timed_out'
        return _response('error',data,error='정밀 분석이 시간 초과되어 중단됐습니다. 기본 결과는 유지됩니다.')
    except Exception as exc:
        logger.warning('정밀 작업 실패: type=%s',type(exc).__name__)
        data['precision_state']='failed'
        return _response('error',data,error='정밀 작업 실행·응답 검증에 실패했습니다. 기본 결과는 유지됩니다.')
    if hashlib.sha256(path.read_bytes()).hexdigest()!=fingerprint:
        data['precision_state']='source_changed'
        return _response('error',data,error='분석 중 파일이 변경되어 비교하지 않았습니다. 원본을 다시 확인하세요.')
    # 작업 결과도 기존 M3 형식·마스킹 표시를 확인한다. 임의 외부 JSON을 비교하지 않는다.
    extract=_module('extract')
    precise=extract.Response.model_validate(precise).model_dump()
    if precise.get('data'):
        precise['data']=extract.DocumentData.model_validate(precise['data']).model_dump()
        if precise['data']['masked'] is not True or precise['data']['reader_backend']!='granite_docling':
            raise ValueError('마스킹된 Granite 작업 결과가 아닙니다.')
        if precise['data']['source_format']!=document['source_format'] or precise['data']['pages']!=document['pages']:
            raise ValueError('기본 문서와 정밀 문서의 위치 기준이 다릅니다.')
    data.update(precision_result=precise,analyzed_pages=pages,document_sha256=fingerprint,
                comparison=_module('document_check').compare_results(basic,precise,pages),
                precision_state='completed' if precise['status']=='success' else 'incomplete')
    return _response('success' if precise['status']=='success' else 'error',data,
                     precise['missing_inputs'],None if precise['status']=='success' else '정밀 분석이 완결되지 않았습니다. 기본 결과를 유지하세요.')


def analyze_document_precisely(file_id:str,file_path:str|None=None,pages:list[int]|None=None,timeout_seconds:int=600)->dict:
    """명시적으로 요청할 때만 별도 프로세스에서 실행. 기본 facts는 수정하지 않는다."""
    try:
        request=Input(file_id=file_id,file_path=file_path,pages=pages,timeout_seconds=timeout_seconds)
    except ValidationError:
        return _response('error',error='file_id·경로·쪽 번호(최대 3개)·시간 제한(1~1800초)의 입력 형식을 확인하세요.')
    if not request.file_path:
        return _response('missing_input',missing=['file_path: M1의 안전한 file_id 경로 매핑 필요'])
    basic=None
    try:
        basic=_module('extract').extract_document_facts(request.file_id,request.file_path)
        return _job(request,basic)
    except Exception as exc:
        logger.warning('정밀 분석 검사 실패: type=%s',type(exc).__name__)
        data=dict(basic_result=deepcopy(basic),precision_result=None,comparison=None,
                  automatic_overwrite=False,precision_state='failed') if basic is not None else {}
        return _response('error',data,error='정밀 분석 입력·응답·파일 상태를 확인하세요. 기본 결과가 있으면 유지됩니다.')


def _worker(path,pages):
    """서비스 프로세스와 격리된 추론 진입점. stdout에는 마스킹된 JSON만 출력."""
    try:
        with redirect_stdout(io.StringIO()):
            import torch
            torch.set_num_threads(4);torch.set_num_interop_threads(1)
            extract=_module('extract')
            extract._validate_file(path)
            if path.suffix.lower()=='.pdf':
                parsed=extract._granite_module().read_pdf(path,pages=pages)
                from pypdf import PdfReader
                with PdfReader(str(path)) as reader:total=len(reader.pages)
            elif path.suffix.lower() in {'.png','.jpg','.jpeg'} and pages==[1]:
                parsed=extract._granite_module().read_image(path);total=1
            else:
                raise ValueError('PDF·이미지와 유효한 쪽 선택이 필요합니다.')
            result=extract._result(*parsed)
            # 부분 문서의 일련번호를 실제 PDF 쪽 번호로 복원한다.
            for fact in result['data']['facts']:fact['page']=pages[fact['page']-1]
            for review_name in ('contract_review','payslip_review'):
                for item in result['data'][review_name].get('items',[]):
                    for evidence in item['evidence']:evidence['page']=pages[evidence['page']-1]
            result['data']['pages']=total
    except Exception as exc:
        logger.warning('정밀 작업 내부 실패: type=%s',type(exc).__name__)
        result=_response('error',error='Granite 작업 실패: 선택 의존성·로컬 모델·장치·출력 상태 확인 필요')
    print(json.dumps(result,ensure_ascii=False))
    return 0 if result['status']=='success' else 1


def main():
    parser=argparse.ArgumentParser(description='M3 정밀 분석 제안 및 선택 실행·비교')
    parser.add_argument('file_path')
    parser.add_argument('--file-id',default='local_precision')
    parser.add_argument('--pages',help='실제 PDF 쪽 번호, 예: 1,3')
    parser.add_argument('--timeout',type=int,default=600)
    parser.add_argument('--run',action='store_true',help='명시적 정밀 분석 요청. 서버 기능 설정도 필요')
    parser.add_argument('--worker',action='store_true',help=argparse.SUPPRESS)
    args=parser.parse_args()
    sys.stdout.reconfigure(encoding='utf-8')
    try:pages=[int(p) for p in args.pages.split(',')] if args.pages else None
    except ValueError:parser.error('--pages에 쉼표로 구분한 정수를 입력하세요.')
    if args.worker:return _worker(Path(args.file_path),pages or [1])
    result=analyze_document_precisely(args.file_id,args.file_path,pages,args.timeout) if args.run else _module('extract').extract_document_facts(args.file_id,args.file_path)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    return int(result['status']=='error')


if __name__=='__main__':
    raise SystemExit(main())
