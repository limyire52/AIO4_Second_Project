"""Question-driven local roster calculation in the existing analysis workspace."""
from importlib import import_module
import re
from .file_store import authorized_file


def _public_laws(reference_date):
    """Only fixed public terms go to M2, never names or uploaded contents."""
    try:
        tools = import_module('1_agent_backend.agent.tools').get_registered_tools()
        response = tools['search_law_articles'](
            issue='근로기준법 제50조 제54조 제55조 제56조', reference_date=reference_date, include_cases=False)
        return [ref for ref in response.get('sources', []) if ref.get('verified') == 'verified']
    except Exception:
        return []


def _evidence(sheets, data, file_id):
    pages = {(sheet['part'], row['row']): row.get('source_page') or index+1 for index, (sheet, row) in enumerate(
        (s, r) for s in sheets for r in s['rows'])}
    basis = next((s.get('location_basis') for s in sheets if s.get('location_basis')), 'office_block')
    method = 'ocr' if any(s.get('extraction_method') == 'ocr' for s in sheets) else 'text'
    facts = []
    for record in data.get('records', []):
        if record.get('off'):
            continue
        source = record.get('source', {})
        row = source.get('row')
        if row is None and source.get('cell'):
            row = int(re.search(r'\d+', source['cell'])[0])
        page = pages.get((source.get('part'), row), 1)
        text = (f"{record['date']} 출근 {record['check_in']} / "
                f"퇴근 {'익일 ' if record.get('check_out_day_offset') else ''}{record['check_out']} / "
                f"휴게 제외 {record['work_minutes']}분 (구조화한 기록)")
        facts.append(dict(file_id=file_id, field='work_hours', value=str(record['work_minutes']), unit='분',
            page=page, raw_text=text, needs_review=True, extraction_method=method, location_basis=basis))
    if data.get('hourly_wage'):
        evidence = next(iter(data.get('rate_evidence', [])), {})
        row = int(re.search(r'\d+', evidence['cell'])[0]) if evidence.get('cell') else None
        facts.append(dict(file_id=file_id, field='hourly_wage', value=data['hourly_wage'], unit='원/시간',
            page=pages.get((evidence.get('part'), row), 1),
            raw_text=f"통상시급 {data['hourly_wage']}원 (문서 셀 또는 추가 답변의 확인값)",
            needs_review=True, extraction_method=method, location_basis=basis))
    return facts, max(pages.values(), default=1)


def local_roster_response(payload, answer=''):
    files = [(file_id, authorized_file(file_id, (payload.get('file_access_tokens') or {}).get(file_id)))
             for file_id in payload.get('file_ids', [])]
    readers = import_module('3_analytics.roster_readers')
    spreadsheets = [(file_id, path) for file_id, path in files if path is not None and path.suffix.lower() in readers.SUPPORTED]
    if not spreadsheets:
        return None
    office = import_module('3_analytics.office_readers')
    dialogue = import_module('3_analytics.roster_conversation')
    question = str(payload.get('question') or '')
    manual = payload.get('payroll')
    previous = payload.get('_roster_state')
    # Ordinary document review keeps its existing path and does not run extra OCR.
    intent = bool(re.search(r'계산|산정|얼마|임금|급여|수당|근무표|근무기록', question))
    if previous is None and not intent and not re.fullmatch(r'[가-힣A-Za-z]{2,30}',question.strip()):
        return None
    sheets = []
    read_failed = False
    try:
        for _, path in spreadsheets:
            sheets.extend(readers.read_roster(path))
    except Exception:
        read_failed = True
    if previous is None and manual is None:
        names = office.worker_names(sheets)
        mentioned = dialogue.mentions(question, names)
        wages = any(word in question for word in ('임금', '급여', '수당', '계산'))
        text = dialogue._values(sheets)
        roster = bool(names) and (bool(re.search(r'근무표|출퇴근|근태|출근|퇴근', text)) or bool(dialogue.engine.RANGE.search(text)))
        explicit_roster = bool(re.search(r'근무표|근무기록|출퇴근|근태', question)) and intent
        calculation_request = bool(re.search(r'계산|산정|얼마', question)) and wages
        bare_name = bool(re.fullmatch(r'[가-힣]{2,5}', question.strip())) and question.strip() not in {'분석','계약서','근로계약서','문서분석'}
        if not ((mentioned and (wages or roster or question.strip() in names)) or explicit_roster or
                ((read_failed or not names) and (calculation_request or bare_name)) or
                (roster and re.search(r'계산|산정|얼마|(?:임금|급여|수당).*알려', question))):
            return None
    user_text = question + ('\n'+str(payload.get('additional_note')) if payload.get('additional_note') else '')
    # Keep only name-free state in sessions. Raw dialogue is never passed to Agent/LLM.
    payload.update(question='선택한 근무자의 근무표 임금 계산', additional_note=None, payroll=None)
    result = dict(status='needs_input', summary_items=[], calculations=[], documents=[],
        missing_inputs=[], matched_issues=[], overall_assessment='needs_review', highlight_text='',
        disclaimer='본 서비스는 조건부 예상 금액과 일반 정보를 제공하며 법률 자문이 아닙니다.')
    if len(spreadsheets) != 1 or len(files) != 1:
        result['missing_inputs'] = ['개인별 근무표 계산에는 XLSX·PDF·HWPX·HWP·이미지 파일 한 개만 첨부하세요. 여러 쪽은 한 PDF에 넣을 수 있습니다.']
        payload['_roster_state'] = previous or {}
        return result
    file_id, path = spreadsheets[0]
    token = payload['file_access_tokens'][file_id]
    if read_failed or not office.worker_names(sheets):
        payload['_roster_state'] = previous or {}
        result['payroll'] = dict(records=[], external_llm_used=False)
        result['missing_inputs'] = ['근무표의 이름 열과 표 구조를 읽지 못했습니다. 이름·날짜·출퇴근·휴게가 보이는 선명한 원본을 올려주세요. 이미지·스캔 PDF에는 서버의 로컬 OCR 모델이 필요하며 자동 다운로드하지 않습니다.']
        result['answer'] = '근무표 판독을 확인해야 하므로 금액을 계산하지 않았습니다. 외부 LLM에 원문을 보내지 않았습니다.'
        return result
    try:
        response, state = dialogue.calculate(path, user_text, token, previous=previous, answer=answer, manual=manual, sheets=sheets)
    except Exception:
        result.update(status='failed', answer='근무표 형식·이름·시급·근무기록을 확인해 주세요. 원문을 외부 AI에 전송하지 않았습니다.')
        return result
    payload['_roster_state'] = state
    data = response['data']
    data['external_llm_used'] = False
    result['payroll'] = data
    result['missing_inputs'] = response['missing_inputs']
    if response.get('error'):
        result['missing_inputs'].append(response['error'])
    success = response['status'] == 'success'
    result['status'] = 'partial' if success else 'failed' if response['status'] == 'error' else 'needs_input'
    if data.get('records') and 'law_refs' not in state:
        state['law_refs'] = _public_laws(payload.get('reference_date', ''))
    refs = state.get('law_refs') or []
    facts, pages = _evidence(sheets, data, file_id)
    if data.get('records'):
        result['documents'] = [dict(file_id=file_id, kind='unknown', status='success', masked=True,
            facts=facts, source_format=path.suffix[1:].lower() if path.suffix.lower() not in {'.png','.jpg','.jpeg'} else 'image',
            location_basis=sheets[0].get('location_basis','office_block'), pages=pages,
            read_summary=dict(text_locations=pages, total_locations=pages, fact_count=len(facts), partial=False))]
    work = sum(r['work_minutes'] for r in data.get('records', []))
    descriptions = [
        (f"선택한 근무자의 {len(data.get('records', []))}일 기록을 읽었습니다. 휴게를 제외한 순근무시간은 {work//60}시간 {work%60}분입니다."
         if data.get('records') else '계산할 대상 이름 또는 근무기록을 확인해 주세요.'),
        (f"통상시급 {data['hourly_wage']}원으로 계산합니다. " +
         ('문서 기재값을 읽었습니다.' if data.get('rate_from_document') else '추가 답변의 값을 반영했습니다.'))
         if data.get('hourly_wage') else '문서에서 유일한 통상시급을 확인하지 못했습니다.',
        f"문서와 추가 답변 조건의 세전 예상 합계는 {data['expected_amount']:,}원입니다."
         if success else '부족한 조건을 아래 추가 질문에 답해 주시면 같은 근무기록으로 계산을 이어갑니다.']
    for index, title in enumerate(['근무기록과 휴게시간', '시급과 계산 조건', '조건부 임금 계산'], 1):
        relevant = [ref for ref in refs if next(iter(str(ref.get('article', '')).split()), '') in (
            {'제50조', '제54조'} if index == 1 else {'제55조', '제56조'})]
        issue_facts = [f for f in facts if (f['field'] == 'hourly_wage') == (index == 2)]
        calculations = []
        if success and index == 3:
            calculations = [dict(calc_type='roster', expected_amount=data['expected_amount'],
                formula='순근무시간 기본분 + 연장·야간·휴일 가산분 + 확인한 주휴·유급휴일 임금',
                assumptions=data.get('assumptions', []),
                rows=[[key, str(value)] for key, value in data.get('components', {}).items()])]
        result['matched_issues'].append(dict(issue_id=index, title=title, description=descriptions[index-1],
            severity='warning', law_refs=relevant, question_spans=[], document_evidence=issue_facts,
            document_checks=[], narrative_evidence=[], calculations=calculations,
            assessment=dict(status='needs_review', label='조건부 예상액' if success else '추가 확인 필요', reason=descriptions[index-1])))
        result['summary_items'].append(dict(topic_id=index, severity='warning', title=title,
            description=descriptions[index-1], law_refs=relevant, source_highlights=[]))
    result['answer'] = ' '.join(descriptions)
    return result
