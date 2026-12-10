"""Route spreadsheets to a local calculation path before any Agent/LLM call."""
from importlib import import_module

from .file_store import authorized_file


def local_roster_response(payload):
    paths = [authorized_file(file_id, (payload.get('file_access_tokens') or {}).get(file_id))
             for file_id in payload.get('file_ids', [])]
    spreadsheets = [path for path in paths if path is not None and path.suffix.lower() == '.xlsx']
    if not spreadsheets and payload.get('payroll') is None:
        return None
    result = dict(status='needs_input', summary_items=[], calculations=[], documents=[],
                  missing_inputs=[], overall_assessment='needs_review', highlight_text='',
                  disclaimer='본 서비스는 조건부 예상 금액과 일반 정보를 제공하며 법률 자문이 아닙니다.')
    if len(spreadsheets) != 1 or len(paths) != 1:
        result['missing_inputs'] = ['개인별 근무표 계산에는 XLSX 파일 한 개만 첨부하세요. 여러 시트는 한 파일에 넣을 수 있습니다.']
        return result
    # Nothing from this request (including question, name, filename) enters graph.run_agent.
    roster = import_module('3_analytics.roster_payroll')
    response = roster.calculate_roster(spreadsheets[0], payload.get('question', ''), payload.get('payroll'))
    result['payroll'] = response['data']
    result['missing_inputs'] = response['missing_inputs']
    if response.get('error'):
        result['missing_inputs'].append(response['error'])
    success = response['status'] == 'success'
    result['status'] = 'partial' if success else 'failed' if response['status'] == 'error' else 'needs_input'
    description = (f"확인한 조건의 세전 예상액은 {response['data']['expected_amount']:,}원입니다. 항목별 계산과 근무기록을 확인하세요."
                   if success else '근무표를 서버 내부에서 읽었습니다. 계산에 필요한 확인 항목을 입력하세요.')
    result['summary_items'] = [dict(topic_id=1, severity='warning', title='개인별 근무표 · 조건부 임금 계산',
                                    description=description, law_refs=[], source_highlights=[])]
    result['answer'] = description
    return result
