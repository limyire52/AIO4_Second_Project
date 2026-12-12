"""Question-driven local roster calculation in the existing analysis workspace."""
from importlib import import_module
from decimal import Decimal, ROUND_HALF_UP
from datetime import date, timedelta
import re
from .file_store import authorized_file
from .roster_followup import interpret_paid_answer, paid_clarification, vague_include


def _requested_pay_scope(text, previous=None):
    """Keep the requested amount separate from the full payroll calculation."""
    if re.fullmatch(r'\s*(?:연장|초과)\s*', text):
        return 'overtime'
    if re.fullmatch(r'\s*(?:전체|총액|합계|모든)\s*', text):
        return 'total'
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


def _public_laws(reference_date, issue='근로기준법 제50조 제54조 제55조 제56조'):
    """Only fixed public terms go to M2, never names or uploaded contents."""
    try:
        tools = import_module('1_agent_backend.agent.tools').get_registered_tools()
        response = tools['search_law_articles'](
            issue=issue, reference_date=reference_date, include_cases=False)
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


def _roster_evidence(sheets, data, state, facts, file_id, token):
    """Present only classifications and amounts returned by the local calculator."""
    from collections import defaultdict
    office = import_module('3_analytics.office_readers')
    dialogue = import_module('3_analytics.roster_conversation')
    names = office.worker_names(sheets)
    name = next((value for value in names if dialogue.identity(value, token) == data.get('worker_id')), None)
    if not name or not data.get('records'):
        return None
    info = dialogue.document_info(sheets, name)
    options = state.get('options') or {}
    note = re.sub(r'\s+', '', info['source'])
    holidays = set(options.get('holiday_dates') or [])
    dated_facts = {fact.get('record_date'): fact for fact in facts if fact.get('record_date')}
    sheet_by_part = {sheet['part']: sheet for sheet in sheets}
    source_pages = {(sheet['part'], row['row']): row.get('source_page') or index
                    for index, (sheet, row) in enumerate(
                        ((sheet, row) for sheet in sheets for row in sheet['rows']), 1)}
    groups = defaultdict(list)
    warnings = []
    for record in data['records']:
        day = date.fromisoformat(record['date'])
        week = (day-timedelta(days=day.weekday())).isoformat()
        work = int(record.get('work_minutes') or 0)
        is_holiday = record['date'] in holidays
        is_sunday = day.weekday() == 6 and '주휴일' in note
        is_saturday = day.weekday() == 5 and bool(re.search(r'토요일.*무급휴무일|무급휴무일.*토요일', note))
        holiday_name = '성탄절' if record['date'][5:] == '12-25' and '성탄절' in note else None
        day_type = ('공휴일' if holiday_name else '주휴일' if is_sunday else
                    '무급휴무일' if is_saturday else '소정근로일')
        overtime = int(record.get('overtime_minutes') or 0) if not is_holiday else 0
        buckets = {'regular': max(0, work-overtime) if not is_holiday else 0,
                   'overtime': overtime, 'holiday_within8': min(work, 480) if is_holiday else 0,
                   'holiday_over8': max(0, work-480) if is_holiday else 0,
                   'night': int(record.get('night_minutes') or 0)}
        fact = dated_facts.get(record['date']) or {}
        origin = record.get('source') or {}
        source_sheet = sheet_by_part.get(origin.get('part')) or {}
        source_row = next((row for row in source_sheet.get('rows', []) if row.get('row') == origin.get('row')), {})
        source_cell = origin.get('cell')
        original_value = next((str(cell.get('value') or '') for cell in source_row.get('cells', {}).values()
                               if cell.get('ref') == source_cell), '') if source_cell else ''
        source = {'file': file_id, 'page': fact.get('page') or source_pages.get((origin.get('part'), origin.get('row'))), 'bbox': None,
                  'raw_text': fact.get('raw_text') or (original_value if name not in original_value else ''),
                  'source_part': fact.get('source_part') or origin.get('part'),
                  'source_cell': fact.get('source_cell') or source_cell}
        if work and not source['raw_text']:
            warnings.append(f"{record['date']} 판독값을 원문과 대조해 주세요.")
        breaks = record.get('breaks') or []
        rest = sum(int(item['end_minutes'])-int(item['start_minutes']) for item in breaks)
        if work and rest < (60 if work >= 480 else 30 if work >= 240 else 0):
            warnings.append(f"{record['date']} 휴게시간을 확인해 주세요.")
        if buckets['night']:
            warnings.append(f"{record['date']} 야간근로가 있습니다.")
        groups[week].append({'date': record['date'], 'weekday': '월화수목금토일'[day.weekday()],
            'day_type': day_type, 'holiday_name': holiday_name,
            'status': '휴무' if record.get('off') else '근무',
            'start': record.get('check_in'), 'end': record.get('check_out'),
            'crosses_midnight': bool(record.get('check_out_day_offset')),
            'break_minutes': rest, 'actual_minutes': work, 'buckets': buckets,
            'confidence': '확인 필요' if not fact and work else '확인됨', 'source': source})
    weeks = []
    for index, (week, days) in enumerate(sorted(groups.items()), 1):
        end = date.fromisoformat(week)+timedelta(days=6)
        subtotal = {key: sum(day['buckets'][key] for day in days) for key in
                    ('regular', 'overtime', 'holiday_within8', 'holiday_over8', 'night')}
        subtotal['actual'] = sum(day['actual_minutes'] for day in days)
        daily_ot = sum(max(0, day['actual_minutes']-480) for day in days
                       if day['day_type'] not in ('주휴일', '공휴일'))
        weekly_ot = max(0, sum(day['actual_minutes'] for day in days
                               if day['day_type'] not in ('주휴일', '공휴일'))-2400)
        rule_note = (f"1일 기준 초과 {daily_ot//60}시간 > 1주 기준 초과 {weekly_ot//60}시간 → 연장 {subtotal['overtime']//60}시간"
                     if daily_ot > weekly_ot else None)
        if subtotal['actual'] > 3120:
            warnings.append(f"{index}주차 주 52시간을 초과했습니다.")
        weeks.append({'label': f"{index}주차 ({date.fromisoformat(week).month}/{date.fromisoformat(week).day}~{end.month}/{end.day})",
                      'days': days, 'subtotal': subtotal, 'weekly_rule_note': rule_note})
    conditions = []
    condition_source = {'file': file_id, 'page': 1, 'bbox': None}
    for sheet in sheets:
        found = False
        for row in sheet['rows']:
            for cell in row['cells'].values():
                value = str(cell.get('value') or '')
                if '상시 근로자' in value and '통상시급' in value:
                    condition_source = {'file': file_id,
                        'page': source_pages.get((sheet['part'], row['row']), 1), 'bbox': None,
                        'raw_text': value, 'source_part': sheet['part'], 'source_cell': cell.get('ref')}
                    found = True
                    break
            if found:
                break
        if found:
            break
    for label, value, effect in (
        ('사업장 규모', '상시 5인 이상' if options.get('premium_applies') is True else
         '가산 미적용' if options.get('premium_applies') is False else '확인 필요',
         '연장·휴일·야간 가산 적용' if options.get('premium_applies') is True else ''),
        ('통상시급', f"{data['hourly_wage']}원" if data.get('hourly_wage') else '확인 필요', '임금 계산'),
        ('1주 기준', '월~일', '주 40시간 판단'),
        ('주휴일', '일요일' if '주휴일' in note else '확인 필요', '주휴 판단'),
        ('무급휴무일', '토요일' if '무급휴무일' in note else '확인 필요', '연장 판단'),
        ('공휴일', '12/25 성탄절' if '성탄절' in note else '문서 기재 기준', '유급휴일 판단')):
        conditions.append({'label': label, 'value': value, 'effect': effect,
                           'source': condition_source})
    labels = {'base': '기본급', 'overtime': '연장 가산분', 'holiday': '휴일 가산분',
              'night': '야간 가산분', 'weekly_paid': '주휴분', 'other_paid': '유급휴일분'}
    contributions = {'base': lambda d: d['actual_minutes'] > 0,
                     'overtime': lambda d: d['buckets']['overtime'] > 0,
                     'holiday': lambda d: d['buckets']['holiday_within8']+d['buckets']['holiday_over8'] > 0,
                     'night': lambda d: d['buckets']['night'] > 0,
                     'weekly_paid': lambda d: d['day_type'] == '주휴일',
                     'other_paid': lambda d: d['day_type'] == '공휴일'}
    zero_reasons = {'overtime': '연장근로가 없어 연장 가산분이 없습니다.',
                    'holiday': '주휴일·공휴일 근무가 없어 휴일 가산분이 없습니다.',
                    'night': '야간근로가 없어 야간 가산분이 없습니다.',
                    'weekly_paid': '확인된 주휴 유급시간이 없어 주휴분이 계산되지 않았습니다.',
                    'other_paid': '확인된 유급휴일 시간이 없어 유급휴일분이 계산되지 않았습니다.'}
    pay_items = []
    for key, label in labels.items():
        if data.get('provisional_paid_defaults') and key in {'weekly_paid', 'other_paid'}:
            continue
        amount = (data.get('components') or {}).get(key)
        if amount is None:
            continue
        dates = [day['date'] for week in weeks for day in week['days'] if contributions[key](day)]
        formula = f"{label} {amount}원: 근무표에서 분류한 해당 날짜와 통상시급을 적용했습니다."
        if key in {'base', 'overtime', 'night'} and data.get('hourly_wage'):
            minutes = int((data.get('minutes') or {}).get(
                {'base': 'work', 'overtime': 'overtime', 'night': 'night'}[key]) or 0)
            hours = f"{minutes / 60:g}"
            premium = ' × 50%' if key != 'base' else ''
            formula = f"{label} {amount}원 = {hours}시간 × {data['hourly_wage']}원{premium}"
        if key == 'holiday' and dates and data.get('hourly_wage'):
            parts = []
            for week in weeks:
                for day in week['days']:
                    if day['date'] not in dates:
                        continue
                    for bucket, percentage in (('holiday_within8', '50%'), ('holiday_over8', '100%')):
                        minutes = day['buckets'][bucket]
                        if minutes:
                            hours = f"{minutes//60}시간" if minutes % 60 == 0 else f"{minutes/60:g}시간"
                            parts.append(f"{day['date'][5:]} {hours} × {data['hourly_wage']}원 × {percentage}")
            formula = f"{label} {amount}원 = " + ' + '.join(parts)
        pay_items.append({'key': key, 'label': label, 'amount': str(amount),
                          'formula_text': formula,
                          'contributing_dates': dates,
                          'zero_reason': zero_reasons.get(key, '해당 근무가 없습니다.') if Decimal(str(amount)) == 0 else None})
    return {'person': {'id': data.get('worker_id')}, 'conditions': conditions,
            'weeks': weeks, 'pay_items': pay_items, 'warnings': list(dict.fromkeys(warnings))}


SCHEDULE_ISSUES = ['연장근로', '야간근로', '휴일근로', '주휴수당', '유급휴일', '주52시간', '휴게시간']


def _schedule_names(sheets):
    office = import_module('3_analytics.office_readers')
    engine = import_module('3_analytics.roster_payroll')
    names = []
    for name in office.worker_names(sheets):
        if len(name) > 30 or '\n' in name:
            continue
        options = engine.Options.model_validate({'worker_name': name, 'overnight_confirmed': True})
        records, _ = engine._records(sheets, name, options)
        if records:
            names.append(name)
    return names


def _classify_schedule(sheets, question):
    names = _schedule_names(sheets)
    has_date = any(re.search(r'20\d{2}-\d{1,2}-\d{1,2}|\d{1,2}/\d{1,2}',
                             str(cell.get('value') or ''))
                   for sheet in sheets for row in sheet['rows'] for cell in row['cells'].values())
    if not names or not has_date:
        return None
    issues = list(SCHEDULE_ISSUES)
    if re.search(r'상여금|통상임금\s*(?:포함|산입)|수당.*통상임금', question):
        issues.append('통상임금')
    return {'document_type': 'schedule', 'issues': issues}


def _sufficiency_schedule(sheets, question, answer, previous_state, token):
    dialogue = import_module('3_analytics.roster_conversation')
    office = import_module('3_analytics.office_readers')
    names = _schedule_names(sheets)
    text = answer or question
    mentioned = dialogue.mentions(text, office.worker_names(sheets))
    if not mentioned and re.search(r'나는|난|저는|제가|전\s|내거|내\s*근무', text):
        mentioned = [name for name in names if name in text]
    name = mentioned[0] if len(mentioned) == 1 else next(
        (item for item in names if dialogue.identity(item, token) == previous_state.get('worker_ref')), None)
    self_request_without_name = bool(re.search(r'(?:내|제)\s*(?:거|꺼|것)', question))
    if not name and len(names) == 1 and not self_request_without_name:
        name = names[0]
    if not name:
        return {'status': 'need_required', 'missing': 'person_filter', 'names': names}
    info = dialogue.document_info(sheets, name)
    engine = import_module('3_analytics.roster_payroll')
    parsed, _ = engine._records(sheets, name, engine.Options.model_validate(
        {**info['options'], 'worker_name': name, 'overnight_confirmed': True}))
    if not parsed:
        return {'status': 'need_required', 'missing': 'work_hours', 'name': name, 'info': info}
    if not info['options'].get('hourly_wage') and not re.search(r'(?:통상\s*)?시급\s*[:：]?\s*[\d,]+\s*원', text):
        return {'status': 'need_required', 'missing': 'hourly_wage', 'name': name, 'info': info}
    return {'status': 'calculable', 'name': name, 'info': info}


def _missing_person_request(text, names, *, allow_bare=False):
    """Recognize an explicit person switch without treating a topic as a name."""
    if text.strip() in names:
        return None
    self_named = (re.search(r'(?:^|\s)(?:(?:나|저)(?:는|가)?|난|전)\s+([가-힣]{2,5}?)(?=(?:인데|입니다|이야|야|이에요|예요)?(?:\s|[,，]))', text)
                  if re.search(r'(?:내|제)\s*(?:거|꺼|것)', text) else None)
    match = (self_named or
             re.fullmatch(r'\s*([가-힣]{2,4})(?:은|는|이|가|의)(?:요)?\s*[?？]?\s*', text) or
             re.match(r'^\s*([가-힣]{2,4})의\s+(?:근무|급여|임금|수당)', text))
    if (not match and allow_bare and
            re.match(r'^\s*[김이박최정강조윤장임한오서신권황안송류홍고문양손배백허유남심노하곽성차주우구민진지엄채원천방공현함변염여추도소석선설마길표명기반왕금옥육인맹제모탁국은편용]', text) and
            not re.match(r'^\s*(?:주휴|연장|유급|휴일|임금|급여|근무|수당|전체|가산|시급|시간|확인|분석|계산|정리|포함|제외)', text) and
            not re.search(r'해줘$|봐줘$|겠어$|맞아요$|주세요$|합니다$|할게$', text.strip())):
        match = re.fullmatch(r'\s*([가-힣]{2,4})\s*[?？]?\s*', text)
    if not match:
        return None
    candidate = match[1]
    topics = {'근무수당', '주휴수당', '연장수당', '야간수당', '휴일수당', '근무시간',
              '근무기록', '근무표', '급여', '임금', '계산식', '이번주', '지난주', '내거', '내꺼',
              '전체', '연장', '포함', '제외', '확인', '분석', '계산', '정리', '주휴', '휴일'}
    return candidate if candidate not in names and candidate not in topics else None


def _work_conditions(info):
    source = re.sub(r'\s+', '', info['source'])
    options = info['options']
    return {**options,
        'workplace_size': '5인 이상' if options.get('premium_applies') is True else
                          '5인 미만' if options.get('premium_applies') is False else None,
        'weekly_holiday': '일' if '주휴일은일요일' in source else None,
        'unpaid_off_day': '토' if '토요일은무급휴무일' in source else None,
        'public_holiday': '유급' if '공휴일은유급휴일' in source or '관공서공휴일은유급휴일' in source else None,
        'holiday_substitution': False if '휴일대체합의없음' in source else None,
        'overnight_rule': '시작일 귀속' if '시작한날의근무로계산' in source else None}


def _respond_schedule(payload, answer, sheets, file_id, path, token, previous_state):
    dialogue = import_module('3_analytics.roster_conversation')
    question = str(payload.get('question') or '')
    classified = _classify_schedule(sheets, answer or question)
    if classified is None:
        return None
    sufficiency = _sufficiency_schedule(sheets, question, answer, previous_state, token)
    names = _schedule_names(sheets)
    base = {'summary_items': [], 'calculations': [], 'documents': [], 'matched_issues': [],
            'missing_inputs': [], 'choices': [], 'disclaimer': '', 'cautions': [],
            'summary': [], 'assumptions': [], 'evidence_ids': [], 'law_ids': [],
            'overall_assessment': 'needs_review', 'payroll': {'external_llm_used': False}}
    if sufficiency['status'] == 'need_required':
        missing = sufficiency['missing']
        if missing == 'person_filter':
            headline = f"근무표에서 {len(names)}명의 근무기록을 찾았습니다."
            question_text = '누구의 근무수당을 계산할까요?'
            options = names
            choices = [{'label': name, 'value': name, 'action': 'select_worker'} for name in names]
        elif missing == 'hourly_wage':
            headline = f"{sufficiency['name']} 님의 근무기록을 찾았습니다."
            question_text = '계산에 사용할 통상시급은 얼마인가요?'
            options = []
            choices = []
        else:
            headline = f"{sufficiency['name']} 님의 근무표에서 근무시간을 읽지 못했습니다."
            question_text = '출퇴근 시각과 휴게시간이 보이는 근무표를 다시 올려주실 수 있나요?'
            options = []
            choices = []
        state = {**previous_state, 'schedule_flow': True, 'pending': [missing]}
        if sufficiency.get('name'):
            state['worker_ref'] = dialogue.identity(sufficiency['name'], token)
        payload['_roster_state'] = state
        payload['_case_memory'] = {'document_type': 'schedule', 'issues': classified['issues'],
            'person_filter': sufficiency.get('name'),
            'work_conditions': _work_conditions(sufficiency['info']) if sufficiency.get('info') else {},
            'answered_questions': previous_state.get('answered_questions', [])}
        return {**base, 'status': 'needs_input', 'headline': headline, 'answer': headline,
                'followup': {'question': question_text, 'options': options},
                'choices': choices, 'missing_inputs': [question_text]}
    name = sufficiency['name']
    state_before = dict(previous_state)
    state_before.pop('pending', None)
    unknown_before = previous_state.get('key_unknown')
    if answer.strip() == '유급시간 알려주기' and unknown_before in {'주휴 유급시간', '유급휴일 유급시간'}:
        question_text = ('주휴 유급시간은 각 주 몇 시간인가요? 예: 주휴는 각 주 8시간씩. '
                         '포함하지 않으면 주휴는 제외라고 답해 주세요.' if unknown_before == '주휴 유급시간' else
                         '유급휴일 자체 임금에 포함할 시간은 총 몇 시간인가요? 예: 유급휴일은 총 8시간. '
                         '포함하지 않으면 유급휴일은 제외라고 답해 주세요.')
        payload['_roster_state'] = {**previous_state, 'pending': ['paid_hours_detail']}
        return {**base, 'status': 'needs_input',
                'answer': f'{name} 님의 {unknown_before}을 확인하겠습니다.',
                'missing_inputs': [question_text]}
    if answer.strip() == '현재 가정 유지' and unknown_before in {'주휴 유급시간', '유급휴일 유급시간'}:
        state_before = {**state_before, 'options': dict(state_before.get('options') or {})}
        if unknown_before == '주휴 유급시간':
            state_before['weekly_scope'] = True
            state_before['options']['weekly_paid_hours'] = {}
        else:
            state_before['other_scope'] = True
            state_before['options']['other_paid_hours'] = '0'
    selection_answer = (name if previous_state.get('pending') == ['person_filter'] else answer)
    if previous_state.get('pending') == ['paid_hours_detail'] and unknown_before in {'주휴 유급시간', '유급휴일 유급시간'}:
        short_hours = re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*(?:시간)?\s*', answer)
        if short_hours:
            selection_answer = (f'주휴는 각 주 {short_hours[1]}시간씩' if unknown_before == '주휴 유급시간' else
                                f'유급휴일은 총 {short_hours[1]}시간')
        elif answer.strip() == '제외':
            selection_answer = ('주휴는 제외' if unknown_before == '주휴 유급시간' else '유급휴일은 제외')
    response, state = dialogue.calculate(path, name+' '+question, token, previous=state_before,
                                         answer=selection_answer, sheets=sheets, assume_modifiers=True)
    state['schedule_flow'] = True
    state['answered_questions'] = list(dict.fromkeys([
        *previous_state.get('answered_questions', []),
        *(['person_filter'] if previous_state.get('pending') == ['person_filter'] else []),
        *(['hourly_wage'] if previous_state.get('pending') == ['hourly_wage'] else [])]))
    payload['_roster_state'] = state
    data = response.get('data') or {}
    if not data.get('records') or data.get('record_issues') or not data.get('expected_amount') and data.get('expected_amount') != 0:
        missing = '근무표의 날짜·출퇴근·휴게 기록을 확인해 주세요.'
        headline = f"{name} 님의 근무기록을 찾았지만 계산에 필요한 시각을 확인하지 못했습니다."
        payload['_case_memory'] = {'person_filter': name, 'document_type': 'schedule',
            'issues': classified['issues'], 'work_conditions': _work_conditions(sufficiency['info']),
            'answered_questions': state['answered_questions']}
        return {**base, 'status': 'needs_input', 'headline': headline, 'answer': headline,
                'followup': {'question': missing, 'options': []}, 'missing_inputs': [missing]}
    facts, pages = _evidence(sheets, data, file_id, token)
    roster_evidence = _roster_evidence(sheets, data, state, facts, file_id, token)
    scope_text = answer or question
    scope = _requested_pay_scope(scope_text, previous_state.get('requested_scope'))
    scope = scope or 'total'
    state['requested_scope'] = scope
    amount = _overtime_amount(data)[3] if scope == 'overtime' else data['expected_amount']
    period = f"{data['records'][0]['date']}~{data['records'][-1]['date']}"
    title = '연장근무수당' if scope == 'overtime' else '근무수당'
    headline = f"{name} 님의 {period} 세전 예상 {title}은 {amount:,}원입니다."
    paid_detail_answer = previous_state.get('pending') == ['paid_hours_detail']
    other_hours = Decimal(str((state.get('options') or {}).get('other_paid_hours') or '0'))
    other_paid = Decimal(str((data.get('components') or {}).get('other_paid') or '0'))
    if paid_detail_answer and unknown_before == '유급휴일 유급시간' and state.get('other_scope'):
        headline = (f"유급휴일 유급시간 {other_hours:g}시간 × 통상시급 {Decimal(str(data['hourly_wage'])):,.0f}원 = "
                    f"{other_paid:,.0f}원을 반영했습니다. {headline}")
    elif paid_detail_answer and unknown_before == '주휴 유급시간' and state.get('weekly_scope'):
        weekly_paid = Decimal(str((data.get('components') or {}).get('weekly_paid') or '0'))
        headline = f"입력한 주휴 유급시간에 따른 주휴분 {weekly_paid:,.0f}원을 반영했습니다. {headline}"
    if answer.strip() == '현재 가정 유지':
        if unknown_before in {'주휴 유급시간', '유급휴일 유급시간'}:
            headline = f"{unknown_before}을 0시간으로 둔 현재 가정을 유지합니다. {headline}"
        elif other_hours > 0:
            headline = f"앞서 입력한 유급휴일 유급시간 {other_hours:g}시간과 유급휴일분 {other_paid:,.0f}원을 유지합니다. {headline}"
        else:
            headline = f"현재 확인된 유급시간 조건을 유지합니다. {headline}"
    minutes = data.get('minutes') or {}
    summary = [f"실근로 {minutes.get('work', 0)//60}시간 · 연장 {minutes.get('overtime', 0)//60}시간 · 휴일 {minutes.get('holiday', 0)//60}시간"]
    components = data.get('components') or {}
    if scope == 'total':
        summary.extend(f"{label}: {int(Decimal(str(components[key]))):,}원" for key, label in
                       (('base', '기본급'), ('overtime', '연장 가산'), ('holiday', '휴일 가산'),
                        ('night', '야간 가산'), ('weekly_paid', '주휴분'),
                        ('other_paid', '유급휴일분')) if key in components and Decimal(str(components[key])) != 0)
    cautions = (roster_evidence or {}).get('warnings', [])[:2]
    assumptions = list(state.get('assumptions') or [])
    key_unknown = state.get('key_unknown')
    followup_question = (f"{key_unknown}을 확인해 주실 수 있나요?" if key_unknown else '다음에는 무엇을 확인할까요?')
    options = (['5인 이상', '5인 미만'] if key_unknown == '사업장 규모' else
               ['유급시간 알려주기', '현재 가정 유지'] if key_unknown else [])
    options.extend(['명세서 비교', '계산식 보기'])
    issues = classified['issues']
    refs = []
    for issue in issues:
        refs.extend(_public_laws(payload.get('reference_date', ''), issue))
    refs = list({(item.get('law'), item.get('article'), item.get('url')): item for item in refs}.values())
    law_ids = [f"{ref.get('law')} {ref.get('article')}" for ref in refs]
    law_lookup_status = 'verified' if refs else 'unavailable'
    payload['_case_memory'] = {'person_filter': name, 'document_type': 'schedule',
        'work_conditions': {**_work_conditions(sufficiency['info']), **state.get('options', {})},
        'issues': issues, 'calc_result': {**data, 'requested_scope': scope, 'requested_amount': amount,
                                         'assumptions': assumptions, 'key_unknown': key_unknown},
        'assumptions': assumptions, 'answered_questions': state['answered_questions']}
    if answer.strip() == '명세서 비교':
        request = '실제 지급액과 비교하려면 해당 기간의 급여명세서(임금명세서)가 필요합니다. 명세서를 첨부해 주세요.'
        return {**base, 'status': 'needs_input', 'answer': request,
            'missing_inputs': [request], 'payroll': {**data, 'requested_scope': scope,
                'requested_amount': amount}}
    if answer.strip() == '계산식 보기':
        formulas = [item['formula_text'] for item in roster_evidence['pay_items']
                    if Decimal(str(item['amount'])) != 0]
        detail = '\n'.join(formulas)
        return {**base, 'status': 'partial',
            'answer': f"{name} 님의 {period} 세전 예상 {title} {amount:,}원의 계산 근거입니다.\n{detail}",
            'law_lookup_status': law_lookup_status, 'law_ids': law_ids,
            'matched_issues': [{'issue_id': index+1, 'title': issue, 'law_refs': refs}
                               for index, issue in enumerate(issues)],
            'followup': {'question': followup_question, 'options': options},
            'choices': [{'label': label, 'value': label, 'action': 'followup'} for label in options],
            'roster_evidence': roster_evidence,
            'payroll': {**data, 'requested_scope': scope, 'requested_amount': amount}}
    return {**base, 'status': 'partial', 'headline': headline, 'answer': headline,
        'law_lookup_status': law_lookup_status,
        'summary': summary[:5], 'cautions': cautions, 'assumptions': assumptions,
        'followup': {'question': followup_question, 'options': options},
        'choices': [{'label': label, 'value': label, 'action': 'followup'} for label in options],
        'evidence_ids': [f"{file_id}:{day['date']}" for week in roster_evidence['weeks'] for day in week['days']],
        'law_ids': law_ids, 'roster_evidence': roster_evidence,
        'payroll': {**data, 'requested_scope': scope, 'requested_amount': amount},
        'matched_issues': [{'issue_id': index+1, 'title': issue, 'law_refs': refs}
                           for index, issue in enumerate(issues)]}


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
    file_id, file_path = spreadsheets[0]
    token = (payload.get('file_access_tokens') or {}).get(file_id, '')
    self_summary = bool(re.search(
        r'(?:(?:나|저)(?:는)?|난|전)\s*[가-힣]{2,5}.*(?:내|제)\s*(?:거|꺼|것)', question))
    self_request = bool(re.search(r'(?:내|제)\s*(?:거|꺼|것)', question) and
                         re.search(r'확인|정리|계산|봐|알려', question))
    if (previous is None and manual is None
            and not re.search(r'근무표|근무기록|출퇴근|근태|임금|급여|수당|계산|산정|얼마', question)
            and not re.fullmatch(r'[가-힣]{2,5}', question.strip())
            and not re.fullmatch(r'확인해\s*줘|확인해\s*주세요', question.strip())
            and not re.search(r'나는\s*\S+인데.*확인해', question)
            and not self_summary and not self_request):
        return None
    # Ordinary document review keeps its existing path and does not run extra OCR.
    intent = self_summary or bool(re.search(r'계산|산정|얼마|임금|급여|수당|근무표|근무기록|확인|봐줘', question))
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
        if _requested_pay_scope(answer) == 'weekly_holiday':
            manual = None
            payload['payroll'] = None
    if (isinstance(previous, dict) and previous.get('worker_candidates') and answer and
            re.search(r'전부\s*다|모두\s*다|전체\s*(?:인원|직원|사람)|다\s*(?:계산|해줘|알려)', answer)):
        previous = None
    previous_state = previous if isinstance(previous, dict) else {}
    current_text = answer or question
    missing_person = _missing_person_request(current_text, office.worker_names(sheets),
        allow_bare=bool(previous_state.get('worker_ref') or previous_state.get('schedule_flow') or
                        'person_filter' in previous_state.get('pending', []))) if not read_failed else None
    if missing_person:
        prompt = '이름 표기를 확인하거나 해당 분의 근무표를 추가해 주세요.'
        payload['_roster_state'] = {**previous_state, 'worker_ref': None, 'pending': ['person_filter']}
        payload['payroll'] = None
        headline = f'현재 근무표에서 {missing_person} 님의 근무기록을 찾지 못했습니다.'
        return {'status': 'needs_input', 'headline': headline, 'answer': headline,
                'missing_inputs': [prompt], 'followup': {'question': prompt, 'options': []},
                'choices': [], 'payroll': None, 'roster_evidence': None}
    is_new_question = (not answer or mode == 'question' or
                       bool(answer and _scope_choice(answer) and
                            re.search(r'계산|산정|얼마|알려|궁금|확인|봐|\?|[은는]\s*$', answer)) or
                       bool(answer and _ambiguous_pay_question(answer) and
                            re.search(r'계산|산정|얼마|알려|궁금|\?', answer)))
    generic_request = is_new_question and _ambiguous_pay_question(current_text)
    waiting_for_scope = bool(previous_state.get('scope_pending'))
    choice = _scope_choice(current_text) if waiting_for_scope else None
    short_scope_choice = (_scope_choice(current_text) if answer and
        re.fullmatch(r'\s*(?:전체|연장|주휴수당|전체(?:근무)?임금|연장(?:근무)?수당)\s*', current_text)
        else None)
    # A named bare allowance request must identify total pay or overtime first.
    ask_scope = bool(is_new_question and not waiting_for_scope and
                     not previous_state.get('scope_resolved_generic') and
                     _ambiguous_pay_question(current_text) and
                     (dialogue.mentions(question, office.worker_names(sheets)) or
                      previous_state.get('worker_ref')) and
                     re.search(r'계산|산정|얼마|알려', current_text))
    if waiting_for_scope:
        requested_scope = choice or short_scope_choice or 'total'
    else:
        requested_scope = short_scope_choice or _requested_pay_scope(
            current_text if (is_new_question or re.fullmatch(
                r'\s*(?:주휴수당|연장(?:근무)?수당|전체(?:근무)?임금)\s*', current_text)) else '',
            previous_state.get('requested_scope'))
    if ask_scope:
        request = '전체 근무임금과 연장근무 임금 중 무엇을 뜻하나요? “전체” 또는 “연장”으로 답해 주세요.'
        selected_names = dialogue.mentions(question, office.worker_names(sheets))
        worker_ref = (dialogue.identity(selected_names[0], token) if selected_names else
                      previous_state.get('worker_ref'))
        if worker_ref:
            payload['_roster_state'] = {**previous_state, 'worker_ref': worker_ref,
                                        'scope_pending': True, 'requested_scope': None}
        return {'status': 'needs_input', 'answer': request, 'missing_inputs': [request],
                'choices': [{'label': '전체근무임금', 'value': '전체', 'action': 'select_scope'},
                            {'label': '연장근무수당', 'value': '연장', 'action': 'select_scope'}],
                'payroll': {'external_llm_used': False}}
    scope_assumed = bool((waiting_for_scope and not choice) or
                         (generic_request and requested_scope == 'total'))
    if isinstance(previous, dict) and previous.get('scope_pending'):
        names = office.worker_names(sheets)
        selected = dialogue.mentions(answer or question, names)
        if selected and len(selected) == 1:
            name = selected[0]
            state = {**previous_state, 'worker_ref': dialogue.identity(name, token),
                     'scope_pending': False, 'pending': []}
            payload['_roster_state'] = state
            payload['_case_memory'] = {'document_type': 'schedule', 'person_filter': name,
                'answered_questions': previous_state.get('answered_questions', [])}
            payload['payroll'] = {**(manual or {}), 'worker_name': name}
            result.update(status='needs_input',
                answer=f"{name} 님의 근무수당을 계산하겠습니다. 전체근무임금과 연장근무수당 중 어떤 항목을 확인할까요?",
                missing_inputs=['전체 근무임금과 연장근무 임금 중 무엇을 뜻하나요? “전체” 또는 “연장”으로 답해 주세요.'],
                choices=[{"label": "전체근무임금", "value": "전체", "action": "select_scope"},
                         {"label": "연장근무수당", "value": "연장", "action": "select_scope"}],
                payroll={"worker_id": state['worker_ref'], "requested_scope": None})
            return result
    if previous is None and manual is None:
        names = office.worker_names(sheets)
        mentioned = dialogue.mentions(question, names)
        wages = any(word in question for word in ('임금', '급여', '수당', '계산'))
        text = dialogue._values(sheets)
        roster = bool(names) and (bool(re.search(r'근무표|출퇴근|근태|출근|퇴근', text)) or bool(dialogue.engine.RANGE.search(text)))
        explicit_roster = bool(re.search(r'근무표|근무기록|출퇴근|근태', question)) and intent
        calculation_request = bool(re.search(r'계산|산정|얼마', question)) and wages
        bare_name = bool(re.fullmatch(r'[가-힣]{2,5}', question.strip())) and question.strip() not in {'분석','계약서','근로계약서','문서분석'}
        if not (self_request or (mentioned and (wages or roster or question.strip() in names)) or explicit_roster or
                ((read_failed or not names) and (calculation_request or bare_name)) or
                (roster and re.search(r'계산|산정|얼마|확인|봐줘|(?:임금|급여|수당).*알려', question))):
            return None
    if (manual is None and not read_failed and len(spreadsheets) == len(files) == 1
            and requested_scope != 'weekly_holiday'
            and (previous_state.get('schedule_flow') or self_summary or self_request or
                 re.search(r'확인해\s*줘|확인해\s*주세요', question))):
        file_id, schedule_path = spreadsheets[0]
        schedule_response = _respond_schedule(payload, answer, sheets, file_id, schedule_path,
            payload['file_access_tokens'][file_id], previous_state)
        if schedule_response is not None:
            return schedule_response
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
            and (previous_state.get('schedule_flow') or
                 not (previous.get('options') or {}).get('weekly_paid_hours'))):
        previous = {**previous, 'options': dict(previous.get('options') or {})}
        previous['weekly_scope'] = False
        previous['options'].pop('weekly_paid_hours', None)
        previous['options']['paid_hours_confirmed'] = False
    # Keep only name-free state in sessions. Raw dialogue is never passed to Agent/LLM.
    payload.update(question='선택한 근무자의 근무표 임금 계산', additional_note=None, payroll=None)
    result = dict(status='needs_input', summary_items=[], calculations=[], documents=[],
        missing_inputs=[], matched_issues=[], overall_assessment='needs_review', highlight_text='',
        disclaimer='본 서비스는 조건부 예상 금액과 일반 정보를 제공하며 법률 자문이 아닙니다.', choices=[])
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
    if (previous is None and
            not previous_state.get('worker_ref') and
            len(office.worker_names(sheets)) > 1 and
            not dialogue.mentions(question, office.worker_names(sheets)) and
            _requested_pay_scope(current_text) != 'weekly_holiday' and
            re.search(r'전체\s*(?:근무|임금|급여|수당|인원|직원|사람)|전원|모두|모든\s*(?:근무자|직원|사람)|근무표\s*에서\s*근무수당', question) and
            re.search(r'임금|급여|수당|계산|산정|얼마', question)):
        names = office.worker_names(sheets)
        summaries = []
        for worker_name in names:
            info = dialogue.document_info(sheets, worker_name)
            worker_options = {**info['options'], 'worker_name': worker_name, 'inputs_confirmed': True,
                              'paid_hours_confirmed': True, 'weekly_paid_hours': {},
                              'other_paid_hours': '0'}
            worker_result = dialogue.engine.calculate_roster(path, '', worker_options, sheets=sheets)
            data = worker_result.get('data') or {}
            records = data.get('records') or []
            summaries.append({"worker_id": dialogue.identity(worker_name, token),
                              "name": worker_name,
                              "hours": (data.get('minutes') or {}).get('work', sum(r.get('work_minutes', 0) for r in records) if records else None),
                              "overtime": (data.get('minutes') or {}).get('overtime'),
                              "holiday": (data.get('minutes') or {}).get('holiday'),
                              "amount": data.get('expected_amount'),
                              "status": worker_result.get('status')})
        visible_summaries = [{key: value for key, value in item.items() if key != 'name'} for item in summaries]
        result['status'] = 'partial'
        result['choices'] = [{"label": item['name'], "value": item['worker_id'], "action": "select_worker"}
                             for item in summaries]
        result['payroll_summary'] = visible_summaries
        calculable = [item for item in summaries if item['status'] == 'success']
        if calculable:
            total_amount = sum(item['amount'] for item in calculable)
            result['answer'] = (f"근무표에 있는 {len(summaries)}명 중 {len(calculable)}명의 근무수당 잠정 합계는 "
                                f"세전 {total_amount:,}원입니다. 주휴수당과 유급휴일 자체 임금은 아직 더하지 않았습니다. "
                                "아래에서 대상별 금액을 확인하고 상세 계산을 선택해 주세요.")
        else:
            result['answer'] = (f"근무표에 있는 {len(summaries)}명의 근무수당은 아직 금액을 확정할 조건이 부족합니다. "
                                "대상별로 확인된 기록과 필요한 조건을 표시했습니다. 상세 계산할 대상을 선택해 주세요.")
        result['missing_inputs'] = []
        payload['_roster_state'] = {"worker_candidates": [item['worker_id'] for item in summaries],
                                    "choices": result['choices'],
                                    "options": {}, "pending": []}
        result['_roster_state'] = payload['_roster_state']
        result['summary_items'] = []
        return result
    if (previous_state.get('worker_candidates') and answer in previous_state['worker_candidates']):
        selected_name = next((name for name in office.worker_names(sheets)
                              if dialogue.identity(name, token) == answer), None)
        if selected_name:
            manual = {**(manual or {}), 'worker_name': selected_name}
            user_text = selected_name
    elif previous_state.get('worker_candidates') and answer and not previous_state.get('worker_ref'):
        selected = dialogue.mentions(answer, office.worker_names(sheets))
        selected_name = selected[0] if len(selected) == 1 else None
    else:
        selected_name = None
    if selected_name and previous_state.get('worker_candidates') and not previous_state.get('worker_ref'):
        worker_ref = dialogue.identity(selected_name, token)
        payload['_roster_state'] = {"worker_ref": worker_ref, "worker_candidates": previous_state['worker_candidates'],
                                    "scope_pending": True, "pending": ['scope'], "options": {}}
        result.update(status='needs_input',
            answer=f"{selected_name} 님의 근무수당을 계산하겠습니다. 전체근무임금과 연장근무수당 중 어떤 항목을 확인할까요?",
            missing_inputs=['전체근무임금 또는 연장근무수당을 선택해 주세요.'],
            choices=[{"label": "전체근무임금", "value": "전체", "action": "select_scope"},
                     {"label": "연장근무수당", "value": "연장", "action": "select_scope"}])
        return result
    if (previous_state.get('scope_after_name') or
            (previous_state.get('scope_resolved_generic') and
             'name' in previous_state.get('pending', []))):
        selected_names = dialogue.mentions(answer or question, office.worker_names(sheets))
        if len(selected_names) == 1:
            worker_ref = dialogue.identity(selected_names[0], token)
            payload['_roster_state'] = {**previous_state, 'worker_ref': worker_ref,
                                        'scope_after_name': False, 'scope_pending': True,
                                        'requested_scope': None}
            prompt = '전체 근무임금과 연장근무 임금 중 무엇을 뜻하나요? “전체” 또는 “연장”으로 답해 주세요.'
            return {'status': 'needs_input', 'answer': prompt, 'missing_inputs': [prompt],
                    'choices': [{'label': '전체근무임금', 'value': '전체', 'action': 'select_scope'},
                                {'label': '연장근무수당', 'value': '연장', 'action': 'select_scope'}],
                    'payroll': {'external_llm_used': False}}
    try:
        response, state = dialogue.calculate(path, user_text, token, previous=previous,
                                             answer=normalized_answer, manual=manual, sheets=sheets)
    except Exception:
        result.update(status='failed', answer='근무표 형식·이름·시급·근무기록을 확인해 주세요. 원문을 외부 AI에 전송하지 않았습니다.')
        return result
    payload['_roster_state'] = state
    if requested_scope == 'weekly_holiday' and 'name' in state.get('pending', []):
        response['missing_inputs'] = ['주휴수당을 계산할 분의 이름을 알려주세요.']
    if (requested_scope == 'weekly_holiday' and response['data'].get('records')
            and not response['data'].get('record_issues')):
        defaults = set(state.get('provisional_paid_defaults') or [])
        weekly_known = bool(state.get('weekly_scope')) and '주휴 유급시간' not in defaults
        if not weekly_known:
            worker = next((name for name in office.worker_names(sheets)
                           if dialogue.identity(name, token) == state.get('worker_ref')), None)
            estimated_hours = (_roster_weekly_estimate(sheets, worker, state,
                                response['data']['records'], dialogue) if worker else None)
            if ('name' in pending_before or
                    (previous_state.get('schedule_flow') and
                     previous_state.get('requested_scope') != 'weekly_holiday')):
                estimated_hours = None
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
    state['scope_resolved_generic'] = bool(state.get('scope_resolved_generic') or generic_request or waiting_for_scope or (
        previous_state.get('scope_resolved_generic') and not (is_new_question and _scope_choice(current_text))))
    if (not state.get('worker_ref') and
            (_ambiguous_pay_question(question) or state['scope_resolved_generic']) and
            'name' in state.get('pending', [])):
        state['scope_after_name'] = True
    payload['_roster_state'] = state
    state['scope_assumed'] = scope_assumed if (waiting_for_scope or generic_request) else bool(
        requested_scope == 'total' and previous_state.get('scope_assumed')
        and not (is_new_question and _scope_choice(current_text)))
    changed_worker = (isinstance(previous, dict) and previous.get('worker_ref') and
                      previous['worker_ref'] != state.get('worker_ref') and bool(response['data'].get('records')))
    if 'paid' in pending_before or (isinstance(previous, dict) and previous.get('last_paid_question')
                                   and previous.get('worker_ref') == state.get('worker_ref')):
        state['last_paid_question'] = True
    data = response['data']
    if changed_worker and previous_state.get('last_paid_question'):
        # Paid-time confirmations belong to the previous worker; ask again before
        # showing a total for the newly selected worker.
        data.pop('expected_amount', None)
        data.pop('exact_amount', None)
        data.pop('requested_amount', None)
        data.pop('provisional_paid_defaults', None)
        response['status'] = 'missing_input'
        state['pending'] = ['paid']
    if requested_scope == 'weekly_holiday' and data.get('records') and 'expected_amount' not in data:
        worker = next((name for name in office.worker_names(sheets) if dialogue.identity(name, token) == state.get('worker_ref')), None)
        data['records'] = []
        state['pending'] = ['paid']
        if worker:
            state['options'] = {**state.get('options', {}), 'worker_name': worker}
    data['external_llm_used'] = False
    data['requested_scope'] = requested_scope
    overtime_details = (_overtime_amount(data) if requested_scope == 'overtime' and
                        data.get('expected_amount') is not None and data.get('hourly_wage') and data.get('minutes')
                        else None)
    if overtime_details:
        data['requested_amount'] = overtime_details[3]
    elif response['status'] == 'success' and requested_scope == 'weekly_holiday':
        data['requested_amount'] = int(Decimal(data['components']['weekly_paid']).quantize(
            Decimal(1), rounding=ROUND_HALF_UP))
        if data.get('provisional_weekly_hours'):
            data['requested_amount'] = int(Decimal(data['components']['weekly_paid']).quantize(
                Decimal(1), rounding=ROUND_HALF_UP))
        elif not state.get('weekly_scope'):
            data.pop('requested_amount', None)
    elif data.get('expected_amount') is not None and requested_scope == 'total':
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
    success = response['status'] == 'success' or bool(data.get('provisional_paid_defaults'))
    result['status'] = ('needs_input' if data.get('provisional_weekly_hours') else
                        'needs_input' if requested_scope == 'weekly_holiday' and data.get('requested_amount') is None else
                        'partial' if success else 'failed' if response['status'] == 'error' else 'needs_input')
    if (data.get('records') or requested_scope == 'weekly_holiday') and (not state.get('law_refs') or
            (state.get('law_refs') and not state.get('law_refs_checked_paragraphs') and
             not any(re.search(r'제\d+항', ref.get('article') or '') for ref in state['law_refs']))):
        state['law_refs'] = _public_laws(payload.get('reference_date', ''))
        state['law_refs_checked_paragraphs'] = True
    refs = state.get('law_refs') or []
    if requested_scope == 'weekly_holiday':
        refs = [ref for ref in refs if ref.get('article') == '제55조 제1항']
    result['law_lookup_status'] = 'verified' if refs else 'unavailable'
    facts, pages = _evidence(sheets, data, file_id, token)
    result['roster_evidence'] = _roster_evidence(sheets, data, state, facts, file_id, token)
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
            (f"미확인 유급시간을 0으로 둔 잠정 세전 계산액은 {data.get('expected_amount', 0):,}원입니다. "
         f"기본 가정: {', '.join(data['provisional_paid_defaults'])}. "
         "이는 해당 수당이 없다는 판단이 아니며 실제 시간을 알려주시면 재계산합니다."
         if success and data.get('provisional_paid_defaults') else
            f"문서와 추가 답변 조건의 세전 예상 합계는 {data.get('expected_amount', 0):,}원입니다."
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
            f"근무표에 적힌 주휴일과 근무시간으로 추정한 주휴수당은 세전 {data.get('requested_amount', 0):,}원입니다. "
            "근무표의 시간이 약정한 소정근로시간이고 각 주에 개근했으며 주휴수당을 이미 받지 않았다는 가정입니다. "
            "일요일에 실제 근무한 시간은 주휴 유급시간에 넣지 않았습니다."
            if data.get('provisional_weekly_hours') else
            f"확인한 주휴 유급시간과 통상시급으로 계산한 주휴분은 {data.get('requested_amount', 0):,}원입니다."
            if success and data.get('requested_amount') is not None else
            '근무표의 주휴일은 읽었지만 주휴 유급시간을 확정할 정보가 부족합니다. 각 주의 주휴 유급시간을 알려주세요.')
    if state.get('scope_assumed'):
        descriptions[2] = '범위가 지정되지 않아 전체 근무임금으로 가정하고 항목별로 나눠 계산했습니다. ' + descriptions[2]
    for index, title in enumerate(['근무기록과 휴게시간', '시급과 계산 조건', '조건부 임금 계산'], 1):
        relevant = (refs if index == 3 else [ref for ref in refs if next(iter(str(ref.get('article', '')).split()), '') in (
            {'제50조', '제54조'} if index == 1 else {'제55조', '제56조'})])
        # 계산 결과의 근거 패널에는 근무기록과 시급의 원문 위치를 함께 연결한다.
        issue_facts = facts if index == 3 else [f for f in facts if (f['field'] == 'hourly_wage') == (index == 2)]
        calculations = []
        if success and index == 3 and data.get('expected_amount') is not None:
            if overtime_details:
                overtime_minutes, overtime_base, overtime_premium, overtime_amount = overtime_details
                calculations = [dict(calc_type='roster', mode='overtime', expected_amount=overtime_amount,
                    formula='연장근무시간의 기본 임금 + 연장근무 가산분',
                    assumptions=[item for item in data.get('assumptions', [])
                                 if not item.startswith('잠정 계산:') and not item.startswith('주휴·유급휴일은')],
                    rows=[['overtime_base', str(overtime_base)], ['overtime_premium', str(overtime_premium)]])]
            elif requested_scope == 'weekly_holiday' and data.get('requested_amount') is not None:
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
                    rows=[[key, str(value)] for key, value in data.get('components', {}).items()
                          if not (data.get('provisional_paid_defaults') and key in {'weekly_paid', 'other_paid'})])]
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
    if success and requested_scope == 'total' and data.get('expected_amount') is not None:
        result['answer'] = (f"근무표 기준 세전 {'잠정 ' if data.get('provisional_paid_defaults') else '예상 '}근무수당은 "
                            f"{data['expected_amount']:,}원입니다.")
        if scope_assumed:
            result['answer'] += ' 범위가 지정되지 않아 전체 근무임금으로 가정했습니다.'
        if data.get('provisional_paid_defaults'):
            result['answer'] += (" 주휴·유급휴일 시간은 미확인이라 0시간으로 둔 잠정액이며, "
                                 "실제 시간을 알려주시면 재계산합니다.")
    if not (requested_scope == 'total' and success):
        result['answer'] = descriptions[2] if (requested_scope == 'weekly_holiday' and data.get('records')) or (success and (data.get('provisional_paid_defaults') or overtime_details)) else result.get('answer') or descriptions[2]
    if (requested_scope == 'total' and not success and data.get('records') and
            'expected_amount' not in data and not ('name' in pending_before and not data.get('hourly_wage'))):
        result['answer'] = '근무수당 금액을 계산하려면 아래 조건을 확인해야 합니다.'
    if changed_worker and result.get('missing_inputs'):
        result['answer'] = '선택한 분의 근무기록으로 계산을 이어갑니다. ' + result['answer']
    return result
