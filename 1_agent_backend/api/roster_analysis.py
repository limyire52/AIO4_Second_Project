"""Question-driven local roster calculation in the existing analysis workspace."""
from importlib import import_module
from decimal import Decimal, ROUND_HALF_UP
from datetime import date, timedelta
import re
from .file_store import authorized_file
from .roster_followup import interpret_paid_answer, paid_clarification, vague_include


def _requested_pay_scope(text, previous=None):
    """Keep the requested amount separate from the full payroll calculation."""
    if re.search(r'(?:연장|초과)\s*(?:근무|근로)?\s*(?:수당|임금|급여)|(?:연장|초과)\s*(?:근무|근로)\s*(?:만|시간)', text):
        return 'overtime'
    if re.search(r'(?:전체|총|모든)\s*(?:근무)?\s*(?:수당|임금|급여)|(?:임금|급여|수당)\s*(?:전체|총액|합계)', text):
        return 'total'
    if re.search(r'주휴\s*(?:수당|일|급여|임금)?', text):
        return 'weekly_holiday'
    return previous if previous in {'total', 'overtime', 'weekly_holiday'} else 'total'


def _ambiguous_pay_question(text):
    """A bare allowance request does not specify the amount to calculate."""
    if re.search(r'연장|초과|야간|휴일|주휴|전체|총액|합계|모든', text):
        return False
    return bool(re.search(r'(?:근무|근로)\s*수당|(?<![가-힣])수당(?![가-힣])', text))


def _scope_choice(text):
    if re.search(r'연장|초과', text):
        return 'overtime'
    if re.search(r'전체|총액|합계|모든', text):
        return 'total'
    if '주휴' in text:
        return 'weekly_holiday'
    return None


def _overtime_amount(data):
    """Overtime wages include the 1x part already counted in base pay."""
    minutes = int((data.get('minutes') or {}).get('overtime') or 0)
    base = Decimal(str(data['hourly_wage'])) * Decimal(minutes) / Decimal(60)
    premium = Decimal(str((data.get('components') or {}).get('overtime') or 0))
    amount = int((base + premium).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    return minutes, base, premium, amount


def _roster_weekly_estimate(sheets, worker, state, records, dialogue):
    """Estimate paid hours only from complete, explicitly designated planned weeks."""
    info = dialogue.document_info(sheets, worker)
    source = re.sub(r'\s+', '', info['source'])
    holiday = re.search(r'주휴일(?:은|:|：)?([월화수목금토일])요일', source)
    options = state.get('options') or {}
    if (not holiday or options.get('record_type') != 'planned' or
            options.get('start_date') or options.get('end_date') or
            not options.get('holidays_confirmed')):
        return None
    weekday = '월화수목금토일'.index(holiday[1])
    by_date = {record['date']: record for record in records}
    if len(by_date) != len(records):
        return None
    weeks = sorted({(date.fromisoformat(day)-timedelta(days=date.fromisoformat(day).weekday())).isoformat()
                    for day in by_date})
    paid_hours = {}
    holidays = set(options.get('holiday_dates') or [])
    for week in weeks:
        monday = date.fromisoformat(week)
        dates = [(monday+timedelta(days=index)).isoformat() for index in range(7)]
        if any(day not in by_date for day in dates) or dates[weekday] not in holidays:
            return None
        regular_minutes = min(2400, sum(min(480, by_date[day]['work_minutes'])
                                        for day in dates if day not in holidays))
        if regular_minutes < 900:
            return None
        paid_hours[week] = str((Decimal(regular_minutes)/Decimal(300)).normalize())
    return paid_hours or None


def _public_laws(reference_date):
    """Only fixed public terms go to M2, never names or uploaded contents."""
    try:
        tools = import_module('1_agent_backend.agent.tools').get_registered_tools()
        response = tools['search_law_articles'](
            issue='근로기준법 제50조 제54조 제55조 제56조', reference_date=reference_date, include_cases=False)
        articles = {(item.get('law'), item.get('article'), item.get('url')): item
                    for item in (response.get('data') or {}).get('articles', [])}
        refs = []
        for ref in response.get('sources', []):
            if ref.get('verified') != 'verified':
                continue
            article = articles.get((ref.get('law'), ref.get('article'), ref.get('url')), {})
            body = article.get('text') or ''
            paragraphs = list(re.finditer(r'(?m)^[^\S\n]*([①-⑳])', body))
            if paragraphs and not re.search(r'제\d+항', ref.get('article') or ''):
                for index, match in enumerate(paragraphs):
                    end = paragraphs[index+1].start() if index+1 < len(paragraphs) else len(body)
                    refs.append({**ref, 'article': f"{ref['article']} 제{ord(match[1])-ord('①')+1}항",
                                 'summary': body[match.start():end].strip()[:240]})
            else:
                refs.append(ref)
        return refs
    except Exception:
        return []


def _evidence(sheets, data, file_id, token):
    pages = {(sheet['part'], row['row']): row.get('source_page') or index+1 for index, (sheet, row) in enumerate(
        (s, r) for s in sheets for r in s['rows'])}
    basis = next((s.get('location_basis') for s in sheets if s.get('location_basis')), 'office_block')
    method = 'ocr' if any(s.get('extraction_method') == 'ocr' for s in sheets) else 'text'
    # M3가 읽은 실제 셀만 근거로 쓴다. 계산한 분수나 사용자 답변을 원문 인용처럼 만들지 않는다.
    names = import_module('3_analytics.office_readers').worker_names(sheets)
    identity = import_module('3_analytics.roster_conversation').identity
    mask_pages = import_module('3_analytics.extract')._mask_pages
    selected_name = next((name for name in names if identity(name, token) == data.get('worker_id')), None)
    source_rows = {(sheet['part'], row['row']): row for sheet in sheets for row in sheet['rows']}

    def source_values(part, row_number, cell_ref=None, *, rate=False):
        row = source_rows.get((part, row_number))
        if not row:
            return []
        cells = [cell for _, cell in sorted(row['cells'].items()) if not cell.get('formula')]
        if cell_ref:
            cells = [cell for cell in cells if cell.get('ref') == cell_ref]
        values = [str(cell.get('value') or '').strip() for cell in cells]
        if not cell_ref:
            if rate:
                amount = re.sub(r'\D', '', str(data.get('hourly_wage') or ''))
                values = [value for value in values if '시급' in value or amount and
                          amount == re.sub(r'\D', '', value)]
            else:
                values = [value for value in values if re.search(
                    r'\d{1,2}:\d{2}|\d{4}-\d{1,2}-\d{1,2}|\d{1,2}월\s*\d{1,2}일', value)]
        # M3의 동일 마스킹 규칙을 적용하고 개인 식별 셀은 근거에서 제외한다.
        return [masked for value in values if value and not any(name in value for name in names)
                for masked in mask_pages([value]) if masked == value]

    def source_text(part, row_number, cell_ref=None, *, rate=False):
        values = source_values(part, row_number, cell_ref, rate=rate)
        return ' : '.join(values) if not cell_ref else next(iter(values), '')

    def highlight_terms(part, row_number, cell_ref=None, *, rate=False):
        return list(dict.fromkeys(value for value in source_values(part, row_number, cell_ref, rate=rate)
                                  if len(value) <= 80))[:4]

    facts = []
    for record in data.get('records', []):
        if record.get('off'):
            continue
        source = record.get('source', {})
        row = source.get('row')
        if row is None and source.get('cell'):
            row = int(re.search(r'\d+', source['cell'])[0])
        page = pages.get((source.get('part'), row))
        text = source_text(source.get('part'), row, source.get('cell'))
        if not page or not text:
            continue
        facts.append(dict(file_id=file_id, field='work_hours', value=str(record['work_minutes']), unit='분',
            page=page, raw_text=text, record_date=record['date'], value_basis='derived',
            source_part=source.get('part') if basis == 'pdf_page' else None,
            source_cell=source.get('cell') if basis == 'pdf_page' else None,
            highlight_terms=(highlight_terms(source.get('part'), row, source.get('cell'))
                             if basis == 'office_block' else highlight_terms(source.get('part'), row)
                             if basis == 'pdf_page' else []),
            needs_review=True, extraction_method=method, location_basis=basis))
    if data.get('hourly_wage') and data.get('rate_from_document'):
        evidence = {}
        for candidate in data.get('rate_evidence', []):
            if str(candidate.get('value')) != str(data['hourly_wage']):
                continue
            found_row = re.search(r'\d+', str(candidate.get('cell', '')))
            candidate_row = source_rows.get((candidate.get('part'), int(found_row[0]))) if found_row else None
            if candidate_row is None or not any(cell.get('ref') == candidate.get('cell')
                                                for cell in candidate_row['cells'].values()):
                continue
            named = [name for name in names if any(name in str(cell.get('value', ''))
                                                  for cell in candidate_row['cells'].values())]
            if named and selected_name not in named:
                continue
            evidence = candidate
            break
        row = int(re.search(r'\d+', evidence['cell'])[0]) if evidence.get('cell') else None
        page = pages.get((evidence.get('part'), row))
        text = source_text(evidence.get('part'), row, rate=True)
        if page and text:
            facts.append(dict(file_id=file_id, field='hourly_wage', value=data['hourly_wage'], unit='원/시간',
                page=page, raw_text=text, value_basis='source',
                source_part=evidence.get('part') if basis == 'pdf_page' else None,
                source_cell=evidence.get('cell') if basis == 'pdf_page' else None,
                highlight_terms=highlight_terms(evidence.get('part'), row, rate=True)
                                if basis in {'office_block', 'pdf_page'} else [],
                needs_review=True, extraction_method=method, location_basis=basis))
    return facts, max(pages.values(), default=1)


def local_roster_response(payload, answer='', mode='answer'):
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
    if (isinstance(previous, dict) and answer and
            re.search(r'근무표(?:를|을)?\s*(?:읽|확인|분석|보)', answer) and
            not dialogue.mentions(answer, office.worker_names(sheets))):
        previous = None
    previous_state = previous if isinstance(previous, dict) else {}
    current_text = answer or question
    is_new_question = (not answer or mode == 'question' or
                       bool(answer and _scope_choice(answer) and
                            re.search(r'계산|산정|얼마|알려|궁금|\?', answer)) or
                       bool(answer and _ambiguous_pay_question(answer) and
                            re.search(r'계산|산정|얼마|알려|궁금|\?', answer)))
    generic_request = is_new_question and _ambiguous_pay_question(current_text)
    waiting_for_scope = bool(previous_state.get('scope_pending'))
    choice = _scope_choice(current_text) if waiting_for_scope else None
    ask_scope = not waiting_for_scope and (
        (generic_request and not previous_state.get('scope_resolved_generic')) or
        (previous_state.get('scope_unresolved') and not (is_new_question and _scope_choice(current_text))))
    requested_scope = (
        choice or 'total' if waiting_for_scope else
        _requested_pay_scope(current_text if is_new_question else '', previous_state.get('requested_scope')))
    scope_assumed = bool(waiting_for_scope and not choice)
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
    pending_before = list(previous.get('pending') or []) if isinstance(previous, dict) else []
    stage_before = previous.get('paid_dialogue_stage') if isinstance(previous, dict) else None
    normalized_answer, included_without_hours = interpret_paid_answer(
        answer, pending_before, previous_paid=bool(isinstance(previous, dict) and previous.get('last_paid_question')),
        stage=stage_before)
    if (requested_scope == 'weekly_holiday' and not is_new_question and 'paid' in pending_before
            and isinstance(previous, dict) and previous.get('provisional_weekly_hours')
            and re.fullmatch(r'\s*(?:네|예|맞아요|맞습니다|맞아|그렇습니다)\s*[.!]?\s*', answer)):
        normalized_answer = '주휴 ' + ', '.join(
            f'{week}={hours}' for week, hours in previous['provisional_weekly_hours'].items())
    choice_before = bool(isinstance(previous, dict) and previous.get('include_choice_pending'))
    choice_target = None
    if choice_before and 'paid' in pending_before:
        has_weekly = '주휴' in answer
        has_other = '유급휴일' in answer or '공휴일' in answer
        if has_weekly != has_other and not re.search(r'\d+(?:\.\d+)?\s*시간', answer):
            choice_target = 'weekly_hours' if has_weekly else 'other_hours'
            included_without_hours = True
        elif not has_weekly and not has_other:
            included_without_hours = False
    if included_without_hours and not pending_before and isinstance(previous, dict):
        # 완료 후 '이번에는 포함해줘'라는 정정은 이전의 제외 선택을 되돌린다.
        # 유급시간은 새로 확인해야 하므로 기존 0시간을 재사용하지 않는다.
        previous = {**previous, 'options': dict(previous.get('options') or {})}
        previous['weekly_scope'] = False
        previous['other_scope'] = False
        for key in ('weekly_paid_hours', 'other_paid_hours', 'paid_hours_confirmed'):
            previous['options'].pop(key, None)
    if (requested_scope == 'weekly_holiday' and is_new_question and isinstance(previous, dict)
            and previous_state.get('requested_scope') != 'weekly_holiday'
            and not (previous.get('options') or {}).get('weekly_paid_hours')):
        previous = {**previous, 'options': dict(previous.get('options') or {})}
        previous['weekly_scope'] = False
        previous['options'].pop('weekly_paid_hours', None)
        previous['options']['paid_hours_confirmed'] = False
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
        response, state = dialogue.calculate(path, user_text, token, previous=previous,
                                             answer=normalized_answer, manual=manual, sheets=sheets)
    except Exception:
        result.update(status='failed', answer='근무표 형식·이름·시급·근무기록을 확인해 주세요. 원문을 외부 AI에 전송하지 않았습니다.')
        return result
    payload['_roster_state'] = state
    if (requested_scope == 'weekly_holiday' and response['data'].get('records')
            and not response['data'].get('record_issues')):
        defaults = set(state.get('provisional_paid_defaults') or [])
        weekly_known = bool(state.get('weekly_scope')) and '주휴 유급시간' not in defaults
        if not weekly_known:
            worker = next((name for name in office.worker_names(sheets)
                           if dialogue.identity(name, token) == state.get('worker_ref')), None)
            estimated_hours = (_roster_weekly_estimate(sheets, worker, state,
                                response['data']['records'], dialogue) if worker else None)
            if (previous_state.get('provisional_weekly_hours') and
                    re.fullmatch(r'\s*(?:아니요|아니오|아니에요|틀려요|다릅니다)\s*[.!]?\s*', answer)):
                estimated_hours = None
                state.pop('provisional_weekly_hours', None)
            defaults.discard('주휴 유급시간')
            state['provisional_paid_defaults'] = sorted(defaults)
            state['weekly_scope'] = False
            state['options'].pop('weekly_paid_hours', None)
            state['options']['paid_hours_confirmed'] = False
            state['pending'] = [item for item in state.get('pending', []) if item != 'paid'] + ['paid']
            response['status'] = 'missing_input'
            response['missing_inputs'] = [item for item in response['missing_inputs']
                                          if not item.startswith('주휴수당과 유급휴일 자체 임금')]
            if estimated_hours:
                settings = {**state['options'], 'worker_name': worker, 'weekly_paid_hours': estimated_hours,
                            'paid_hours_confirmed': True, 'other_paid_hours': '0'}
                scoped = dialogue.engine.calculate_roster(path, '', settings, sheets=sheets)
                if scoped['status'] == 'success':
                    for key in ('expected_amount', 'exact_amount', 'components', 'minutes', 'assumptions'):
                        response['data'][key] = scoped['data'][key]
                    response['data']['provisional_weekly_hours'] = estimated_hours
                    state['provisional_weekly_hours'] = estimated_hours
                    response['data'].pop('provisional_paid_defaults', None)
                    response['status'] = 'success'
                    response['missing_inputs'] = [
                        '근무표 시간이 약정한 소정근로시간이고 각 주 개근·계속 근로했으며 '
                        '주휴수당을 아직 받지 않았나요? 맞으면 “맞아요”라고 답해 주세요.']
                else:
                    response['data'].pop('expected_amount', None)
            else:
                response['missing_inputs'].append(
                    '주휴일은 확인했지만 소정근로시간·개근 여부와 주휴 유급시간을 확정할 수 없습니다. '
                    '각 주의 주휴 유급시간을 알려주세요. 예: 주휴는 각 주 8시간씩.')
                response['data'].pop('expected_amount', None)
        else:
            state.pop('provisional_weekly_hours', None)
            worker = next((name for name in office.worker_names(sheets)
                           if dialogue.identity(name, token) == state.get('worker_ref')), None)
            if worker:
                settings = {**state['options'], 'worker_name': worker,
                            'paid_hours_confirmed': True, 'other_paid_hours': '0'}
                scoped = dialogue.engine.calculate_roster(path, '', settings, sheets=sheets)
                if scoped['status'] == 'success' and not any(item != 'paid' for item in state.get('pending', [])):
                    for key in ('expected_amount', 'exact_amount', 'components', 'minutes', 'assumptions'):
                        response['data'][key] = scoped['data'][key]
                    response['data'].pop('provisional_paid_defaults', None)
                    response['status'] = 'success'
                    response['missing_inputs'] = []
                    state['pending'] = []
    state['requested_scope'] = requested_scope
    state['scope_unresolved'] = bool(ask_scope)
    state['scope_pending'] = False
    state['scope_resolved_generic'] = bool(waiting_for_scope or (
        previous_state.get('scope_resolved_generic') and not (is_new_question and _scope_choice(current_text))))
    state['scope_assumed'] = scope_assumed if waiting_for_scope else bool(
        requested_scope == 'total' and previous_state.get('scope_assumed')
        and not (is_new_question and _scope_choice(current_text)))
    changed_worker = (isinstance(previous, dict) and previous.get('worker_ref') and
                      previous['worker_ref'] != state.get('worker_ref') and bool(response['data'].get('records')))
    if ask_scope and response['data'].get('records'):
        # Keep the parsed worker in the session, but do not expose an unrequested amount.
        state['scope_pending'] = True
        state['pending'] = ['scope']
        result['payroll'] = dict(worker_id=state.get('worker_ref'), records=response['data']['records'],
                                 external_llm_used=False)
        result['answer'] = '전체 근무임금과 연장근무 임금 중 어떤 금액을 계산할까요?'
        result['missing_inputs'] = [
            '전체 근무임금과 연장근무 임금 중 무엇을 뜻하나요? “전체” 또는 “연장”으로 답해 주세요.']
        return result
    if 'paid' in pending_before or (isinstance(previous, dict) and previous.get('last_paid_question')
                                   and previous.get('worker_ref') == state.get('worker_ref')):
        state['last_paid_question'] = True
    data = response['data']
    data['external_llm_used'] = False
    data['requested_scope'] = requested_scope
    overtime_details = _overtime_amount(data) if response['status'] == 'success' and requested_scope == 'overtime' else None
    if overtime_details:
        data['requested_amount'] = overtime_details[3]
    elif response['status'] == 'success' and requested_scope == 'weekly_holiday':
        data['requested_amount'] = int(Decimal(data['components']['weekly_paid']).quantize(
            Decimal(1), rounding=ROUND_HALF_UP))
    elif response['status'] == 'success':
        data['requested_amount'] = data['expected_amount']
    result['payroll'] = data
    result['missing_inputs'] = response['missing_inputs']
    if 'paid' in state.get('pending', []):
        stage = ('weekly_hours' if state.get('other_scope') else
                 'other_hours' if state.get('weekly_scope') else
                 (choice_target or ('other_hours' if stage_before == 'other_hours' else 'weekly_hours')))
        state['paid_dialogue_stage'] = stage
        state['paid_prompt_count'] = (int(previous.get('paid_prompt_count') or 0) + 1
                                      if included_without_hours and isinstance(previous, dict)
                                      and stage_before == stage else 1 if included_without_hours else 0)
    else:
        state.pop('paid_dialogue_stage', None)
        state.pop('paid_prompt_count', None)
    state.pop('include_choice_pending', None)
    if (requested_scope != 'weekly_holiday' and 'paid' in state.get('pending', []) and
            (included_without_hours or 'paid' in pending_before) and
            (included_without_hours or state.get('weekly_scope') or state.get('other_scope'))):
        # 포함 의사나 일부 조건만 확인됐으면 시간을 추정하지 않고 남은 값만 다시 묻는다.
        paid_question = paid_clarification(bool(state.get('weekly_scope')), bool(state.get('other_scope')),
                                          repeated=bool(state.get('paid_prompt_count', 0) > 1),
                                          target=state.get('paid_dialogue_stage'))
        result['missing_inputs'] = [paid_question, *(item for item in result['missing_inputs']
                                                     if not item.startswith('주휴수당과 유급휴일 자체 임금'))]
        if included_without_hours:
            result['answer'] = ('시간 값이 아직 없어 금액을 바꾸지 않았습니다.' if state['paid_prompt_count'] > 1
                                else '포함 요청은 확인했습니다. 계산에 필요한 시간을 순서대로 확인하겠습니다.')
    elif len(pending_before) > 1 and vague_include(answer):
        # 여러 조건을 한꺼번에 묻던 중의 '포함해줘'는 대상이 불명확하다.
        choice = '어떤 항목을 포함할까요? 주휴수당, 유급휴일 자체 임금 또는 다른 항목을 말씀해 주세요.'
        result['answer'] = '포함할 항목을 먼저 확인하겠습니다.'
        result['missing_inputs'] = [choice, *result['missing_inputs']]
        state['include_choice_pending'] = True
    if response.get('error'):
        result['missing_inputs'].append(response['error'])
    success = response['status'] == 'success'
    result['status'] = ('needs_input' if data.get('provisional_weekly_hours') else
                        'partial' if success else 'failed' if response['status'] == 'error' else 'needs_input')
    if data.get('records') and ('law_refs' not in state or
            (state.get('law_refs') and not state.get('law_refs_checked_paragraphs') and
             not any(re.search(r'제\d+항', ref.get('article') or '') for ref in state['law_refs']))):
        state['law_refs'] = _public_laws(payload.get('reference_date', ''))
        state['law_refs_checked_paragraphs'] = True
    refs = state.get('law_refs') or []
    if requested_scope == 'weekly_holiday':
        refs = [ref for ref in refs if ref.get('article') == '제55조 제1항']
    facts, pages = _evidence(sheets, data, file_id, token)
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
        (f"미확인 유급시간을 0으로 둔 잠정 세전 계산액은 {data['expected_amount']:,}원입니다. "
         f"기본 가정: {', '.join(data['provisional_paid_defaults'])}. "
         "이는 해당 수당이 없다는 판단이 아니며 실제 시간을 알려주시면 재계산합니다."
         if success and data.get('provisional_paid_defaults') else
         f"문서와 추가 답변 조건의 세전 예상 합계는 {data['expected_amount']:,}원입니다."
         if success else '부족한 조건을 아래 추가 질문에 답해 주시면 같은 근무기록으로 계산을 이어갑니다.')]
    if success and overtime_details:
        overtime_minutes, overtime_base, overtime_premium, overtime_amount = overtime_details
        descriptions[2] = (
            f"확인된 근무기록의 연장근무 {overtime_minutes//60}시간 {overtime_minutes%60}분에 대한 "
            f"조건부 세전 임금은 {overtime_amount:,}원입니다. "
            f"연장시간의 기본 임금 {int(overtime_base):,}원과 가산분 {int(overtime_premium):,}원을 합한 금액입니다."
        )
    elif requested_scope == 'weekly_holiday':
        descriptions[2] = (
            f"근무표에 적힌 주휴일과 근무시간으로 추정한 주휴수당은 세전 {data['requested_amount']:,}원입니다. "
            "근무표의 시간이 약정한 소정근로시간이고 각 주에 개근했으며 주휴수당을 이미 받지 않았다는 가정입니다. "
            "일요일에 실제 근무한 시간은 주휴 유급시간에 넣지 않았습니다."
            if data.get('provisional_weekly_hours') else
            f"확인한 주휴 유급시간과 통상시급으로 계산한 주휴분은 {data['requested_amount']:,}원입니다."
            if success else
            '근무표의 주휴일은 읽었지만 주휴 유급시간을 확정할 정보가 부족합니다. 각 주의 주휴 유급시간을 알려주세요.')
    if state.get('scope_assumed'):
        descriptions[2] = '“근무수당”은 전체 근무임금으로 가정했습니다. ' + descriptions[2]
    for index, title in enumerate(['근무기록과 휴게시간', '시급과 계산 조건', '조건부 임금 계산'], 1):
        relevant = (refs if index == 3 else [ref for ref in refs if next(iter(str(ref.get('article', '')).split()), '') in (
            {'제50조', '제54조'} if index == 1 else {'제55조', '제56조'})])
        # 계산 결과의 근거 패널에는 근무기록과 시급의 원문 위치를 함께 연결한다.
        issue_facts = facts if index == 3 else [f for f in facts if (f['field'] == 'hourly_wage') == (index == 2)]
        calculations = []
        if success and index == 3:
            if overtime_details:
                overtime_minutes, overtime_base, overtime_premium, overtime_amount = overtime_details
                calculations = [dict(calc_type='roster', mode='overtime', expected_amount=overtime_amount,
                    formula='연장근무시간의 기본 임금 + 연장근무 가산분',
                    assumptions=[item for item in data.get('assumptions', [])
                                 if not item.startswith('잠정 계산:') and not item.startswith('주휴·유급휴일은')],
                    rows=[['overtime_base', str(overtime_base)], ['overtime_premium', str(overtime_premium)]])]
            elif requested_scope == 'weekly_holiday':
                calculations = [dict(calc_type='roster', mode='weekly_holiday',
                    expected_amount=data['requested_amount'],
                    formula=('근무표에서 추정한 주별 소정근로시간 ÷ 5 × 통상시급' if data.get('provisional_weekly_hours')
                             else '확인한 주별 주휴 유급시간 × 통상시급'),
                    assumptions=[item for item in data.get('assumptions', []) if not item.startswith('잠정 계산:')] +
                        (['근무표 시간이 약정 소정근로시간이고 각 주 개근 및 계속 근로를 가정했습니다. 주휴수당 기지급 여부는 미확인입니다.']
                         if data.get('provisional_weekly_hours') else []),
                    rows=[['weekly_paid', data['components']['weekly_paid']]])]
            else:
                calculations = [dict(calc_type='roster', mode='total', expected_amount=data['expected_amount'],
                    formula='순근무시간 기본분 + 연장·야간·휴일 가산분 + 확인한 주휴·유급휴일 임금',
                    assumptions=data.get('assumptions', []),
                    rows=[[key, str(value)] for key, value in data.get('components', {}).items()])]
        result['matched_issues'].append(dict(issue_id=index, title=title, description=descriptions[index-1],
            severity='warning', law_refs=relevant, question_spans=[], document_evidence=issue_facts,
            document_checks=[], narrative_evidence=[], calculations=calculations,
            assessment=dict(status='needs_review', label=('잠정 계산' if data.get('provisional_paid_defaults') and not overtime_details
                         else '조건부 예상액') if success else '추가 확인 필요', reason=descriptions[index-1])))
        result['summary_items'].append(dict(topic_id=index, severity='warning', title=title,
            description=descriptions[index-1], law_refs=relevant, source_highlights=[]))
    # 같은 입력 부족 문장을 반복하지 않고, 방금 완료한 단계와 다음 단계를 알린다.
    if not success and not result.get('answer'):
        if 'name' in state.get('pending', []):
            result['answer'] = '근무표를 확인했습니다. 계산할 분의 이름을 한 명 알려주세요.'
        elif ('name' in pending_before or changed_worker) and data.get('records'):
            result['answer'] = '선택한 분의 근무기록으로 계산을 이어갑니다. 아래 추가 조건을 확인해 주세요.'
    # 질문한 금액 또는 부족한 조건을 먼저 답하고, 판독 과정은 항목별 근거에 둔다.
    result['answer'] = descriptions[2] if (requested_scope == 'weekly_holiday' and data.get('records')) or (success and (data.get('provisional_paid_defaults') or overtime_details)) else result.get('answer') or descriptions[2]
    return result
