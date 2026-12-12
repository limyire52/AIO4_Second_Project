"""Deterministic roster dialogue. Raw names/text never leave the local call."""
from datetime import date, timedelta
from decimal import Decimal
from importlib import import_module
from copy import deepcopy
import hashlib
import hmac
import re

office = import_module('3_analytics.office_readers')
engine = import_module('3_analytics.roster_payroll')
MONEY = r'(\d{1,3}(?:,\d{3})+|\d+)(?:\.(\d{1,4}))?'
header_role = import_module('3_analytics.roster_headers').header_role


def mentions(text, names):
    return [name for name in names if re.search(r'(?<![가-힣A-Za-z])'+re.escape(name)+r'(?=$|인데|이라|입니다|[의은는이가을를님와과로\s,.:!?])', text)]


def identity(name, token):
    return 'worker_'+hmac.new(token.encode(), name.encode(), hashlib.sha256).hexdigest()[:16]


def _values(sheets):
    return '\n'.join(str(c['value']) for s in sheets for r in s['rows'] for c in r['cells'].values() if not c.get('formula'))


def _rate(value):
    try:
        number = engine._number(str(value).strip().replace('원', ''), Decimal('1000000000'))
        return str(number) if number > 0 else None
    except ValueError:
        return None


def document_info(sheets, name):
    text = _values(sheets)
    compact = re.sub(r'\s+', '', text)
    rates, personal_rates, evidence, days = set(), set(), [], set()
    for sheet in sheets:
        years = set(re.findall(r'(\d{4})\s*년', _values([sheet])))
        year = next(iter(years)) if len(years) == 1 else sheet.get('year')
        name_col = rate_col = None
        for index, row in enumerate(sheet['rows']):
            cells = row['cells']
            for col, cell in cells.items():
                if cell.get('formula'): continue
                val = str(cell['value']).strip()
                if header_role(val) == 'name': name_col = col
                if header_role(val) == 'rate': rate_col = col
                # Explicit hourly rates only; totals including allowances are ambiguous.
                match = re.search(r'통상\s*시급\s*[:：]?\s*'+MONEY+r'\s*원', val)
                if not match:
                    match = re.fullmatch(r'시급\s*[:：]?\s*'+MONEY+r'\s*원', val)
                found = _rate(match[1]+('.'+match[2] if match[2] else '')) if match else None
                if header_role(val) == 'rate' and col+1 in cells and not cells[col+1].get('formula'):
                    found = _rate(cells[col+1]['value'])
                if found:
                    rates.add(found)
                    evidence.append(dict(part=sheet['part'], cell=cell['ref'], value=found))
                try:
                    day = engine._day(val, year)
                    if day: days.add(day)
                except ValueError:
                    pass
            if (name_col and rate_col and name_col in cells and str(cells[name_col]['value']).strip() == name
                    and rate_col in cells and not cells[rate_col].get('formula')):
                found = _rate(cells[rate_col]['value'])
                if found:
                    personal_rates.add(found)
                    evidence.append(dict(part=sheet['part'], cell=cells[rate_col]['ref'], value=found))
    chosen = personal_rates or rates
    options = {}
    if len(chosen) == 1: options['hourly_wage'] = next(iter(chosen))
    if (re.search(r'(?:상시)?(?:근로자|직원)?5인이상', compact) and '성인' in compact
            and re.search(r'일반(?:\(법정\))?근로시간제', compact)):
        options['premium_applies'] = True
    if re.search(r'종료시각이시작시각보다이르면다음날|익일퇴근|다음날퇴근', compact):
        options['overnight_confirmed'] = True
    options['record_type'] = 'actual' if re.search(r'실제근무기록|실제출퇴근|근태기록', compact) else 'planned'
    holidays = set()
    weekday = re.search(r'주휴일(?:은|:|：)?([월화수목금토일])요일|휴일(?:은)?([월화수목금토일])요일만', compact)
    if weekday:
        wanted = '월화수목금토일'.index(weekday[1] or weekday[2])
        holidays.update(d for d in days if date.fromisoformat(d).weekday() == wanted)
    named_holiday = False
    for sheet in sheets:
        years = set(re.findall(r'(\d{4})\s*년', _values([sheet])))
        year = next(iter(years)) if len(years) == 1 else sheet.get('year')
        for index, row in enumerate(sheet['rows']):
            for col, cell in row['cells'].items():
                if cell.get('formula'): continue
                try: day = engine._day(str(cell['value']), year)
                except ValueError: continue
                if not day: continue
                label = str(cell['value'])
                if index and not sheet.get('notes_only'):
                    above = sheet['rows'][index-1]['cells'].get(col, {})
                    try: above_day = engine._day(str(above.get('value','')),year)
                    except ValueError: above_day = None
                    if not above.get('formula') and above_day in (None,day):
                        label += ' '+str(above.get('value', ''))
                if re.search(r'성탄절|크리스마스|공휴일|추석|설날|대체휴일|광복절|어린이날|개천절|한글날|현충일|삼일절|3[·.]1절', label):
                    holidays.add(day); named_holiday = True
    if weekday and (named_holiday or re.search(r'공휴일(?:은)?없음|휴일(?:은)?[월화수목금토일]요일만', compact)):
        options.update(holiday_dates=sorted(holidays), holidays_confirmed=True)
    weeks = sorted({(date.fromisoformat(d)-timedelta(days=date.fromisoformat(d).weekday())).isoformat() for d in days})
    return dict(options=options, weeks=weeks, days=sorted(days), rate_evidence=evidence,
                rate_conflict=len(chosen) > 1, source=text)


def _apply_answer(text, options, state, info):
    """Latest explicit answer wins. Unknown/ambiguous text stays a question."""
    rules=import_module('3_analytics.roster_answer_rules')
    errors=state.setdefault('answer_errors',{})
    rules.explicit_period(text,options,errors)
    text=rules.numeric_corrections(text,errors)
    compact = re.sub(r'\s+', '', text)
    rate = re.search(r'(?:통상\s*)?시급(?:은|이|을|으로)?\s*[:：]?\s*'+MONEY+r'\s*원', text)
    if rate:
        value = _rate(rate[1]+('.'+rate[2] if rate[2] else ''))
        if value: options['hourly_wage'] = value; state['rate_from_answer'] = True
    if (re.search(r'5인이상', compact)
            and not re.search(r'아니|아님|않|미성년', compact)):
        options['premium_applies'] = True
    if re.search(r'가산(?:수당)?(?:은|는)?(?:미적용|제외|적용안)', compact): options['premium_applies'] = False
    if re.search(r'5인미만', compact): options['premium_applies'] = False
    if re.search(r'탄력근로|선택근로|미성년', compact): options['premium_applies'] = None
    if re.search(r'(?:익일|다음날)(?:퇴근|이맞|입니다)|자정넘.*다음날', compact):
        options['overnight_confirmed'] = not bool(re.search(r'아니|아님|않', compact))
    if '실제근무' in compact or '실제기록' in compact: options['record_type'] = 'actual'
    if '예정' in compact or '예상' in compact: options['record_type'] = 'planned'
    if re.search(r'근무분만|실근무분만|근무한시간만', compact) or (
            '주휴' in compact and re.search(r'유급휴일|공휴일', compact) and re.search(r'제외|빼고|포함하지않', compact)
            and not re.search(r'\d+시간', compact)):
        options.update(weekly_paid_hours={}, other_paid_hours='0')
        state.update(weekly_scope=True, other_scope=True)
    weekly = re.search(r'주휴(?:수당)?(?:은|는)?([^,;\n]*)', text)
    if weekly:
        part = re.split(r'기타|유급휴일|공휴일|성탄절', weekly[1])[0]
        if re.search(r'제외|없음|대상.*아님|미포함|빼', part):
            options['weekly_paid_hours'] = {}; state['weekly_scope'] = True
        hours = re.search(r'(\d+(?:\.\d+)?)\s*시간', part)
        if hours and (len(info['weeks']) == 1 or re.search(r'씩|각|매주|모두|주별|두\s*주|2\s*주', part)):
            options['weekly_paid_hours'] = {week: hours[1] for week in info['weeks']}
            state['weekly_scope'] = True
    dated = re.findall(r'(\d{4}-\d{2}-\d{2})\s*(?:주휴\s*)?=\s*(\d+(?:\.\d+)?)', text)
    if dated and '주휴' in text:
        options['weekly_paid_hours'] = dict(dated); state['weekly_scope'] = True
    paid = re.search(r'(?:기타\s*)?(?:유급휴일|공휴일|성탄절)(?:\s*임금|\s*수당)?(?:은|는)?([^,;\n]*)', text)
    if paid:
        part = paid[1]
        if re.search(r'제외|없음|미포함|빼', part):
            options['other_paid_hours'] = '0'; state['other_scope'] = True
        hours = re.search(r'(\d+(?:\.\d+)?)\s*시간', part)
        if hours:
            options['other_paid_hours'] = hours[1]; state['other_scope'] = True
    holiday_answer = re.search(r'(?:실제\s*)?휴일\s*날짜(?:는|은)?\s*[:：]?([^\n;]*)', text)
    if holiday_answer:
        dates = re.findall(r'\d{4}-\d{2}-\d{2}', holiday_answer[1])
        if dates or re.search(r'없음|없어', holiday_answer[1]):
            options.update(holiday_dates=dates, holidays_confirmed=True)
    if compact in {'네', '네맞아요', '맞아요', '맞아'} and state.get('pending') == ['premium']:
        options['premium_applies'] = True
    options['paid_hours_confirmed'] = bool(state.get('weekly_scope') and state.get('other_scope'))


def calculate(path, question, token, previous=None, answer='', manual=None, *, sheets=None,
              assume_modifiers=False):
    """Return public Tool result + name-free server session state."""
    state = deepcopy(previous or {})
    fingerprint = hashlib.sha256(path.read_bytes()).hexdigest()
    if state.get('file_hash') and state['file_hash'] != fingerprint:
        return dict(status='error', data={}, sources=[], missing_inputs=[], error='근무표 파일이 변경되었습니다. 다시 업로드해 주세요.'), state
    if sheets is None:
        sheets = import_module('3_analytics.roster_readers').read_roster(path)
    names = office.worker_names(sheets)
    selected = mentions(answer or question, names)
    if manual and manual.get('worker_name'):
        selected = [n for n in names if n == manual['worker_name'].strip()]
        if not selected: state.pop('worker_ref', None)
    name = next((n for n in names if identity(n, token) == state.get('worker_ref')), None)
    if len(selected) == 1:
        if name and name != selected[0]: state = {}
        name = selected[0]
    elif len(selected) > 1:
        name = None
        state.pop('worker_ref', None)
    state['file_hash'] = fingerprint
    if not name:
        state['pending'] = ['name']
        return dict(status='missing_input', data={'records': [], 'external_llm_used': False}, sources=[],
                    missing_inputs=['계산할 분의 이름을 한 명 알려주세요.'], error=None), state
    state['worker_ref'] = identity(name, token)
    info = document_info(sheets, name)
    options = dict(state.get('options') or {})
    for key, value in info['options'].items(): options.setdefault(key, value)
    if manual:
        checked = engine.Options.model_validate(manual).model_dump(exclude_unset=True)
        options.update({k: v for k, v in checked.items() if k != 'worker_name'})
        if manual.get('paid_hours_confirmed'): state.update(weekly_scope=True, other_scope=True)
    # The parser verifies the recorded intervals. These are still conditional
    # document-based estimates, not human-reviewed legal calculation approvals.
    options.setdefault('inputs_confirmed', True)
    _apply_answer(answer or question, options, state, info)
    if assume_modifiers:
        assumptions = []
        unknown = []
        assumed = set(state.get('assumed_fields') or [])
        if re.search(r'5\s*인\s*(?:이상|미만)|가산(?:수당)?', answer or question):
            assumed.discard('premium')
        if re.search(r'휴일\s*날짜', answer or question):
            assumed.discard('holidays')
        if options.get('premium_applies') is None or 'premium' in assumed:
            options['premium_applies'] = True
            assumptions.append('상시 근로자 5인 이상으로 가정했습니다.')
            unknown.append('사업장 규모')
            assumed.add('premium')
        if not options.get('holidays_confirmed') or 'holidays' in assumed:
            options['holidays_confirmed'] = True
            options.setdefault('holiday_dates', [])
            assumptions.append('문서에서 특정되지 않은 휴일은 일반 근로일로 가정했습니다.')
            unknown.append('휴일 처리')
            assumed.add('holidays')
        if not options.get('paid_hours_confirmed'):
            source = re.sub(r'\s+', '', info['source'])
            records, record_issues = engine._records(sheets, name, engine.Options.model_validate(
                {**options, 'worker_name': name, 'overnight_confirmed': True}))
            if not record_issues and records:
                by_date = {item['date']: item for item in records}
                if re.search(r'주휴일(?:은|:|：)?일요일', source):
                    inferred = {}
                    for week in info['weeks']:
                        monday = date.fromisoformat(week)
                        weekdays = [(monday+timedelta(days=offset)).isoformat() for offset in range(5)]
                        active = [by_date.get(day) for day in weekdays if by_date.get(day, {}).get('work_minutes', 0) > 0]
                        if len(active) >= 4 and sum(item['work_minutes'] for item in active) >= 900:
                            inferred[week] = '8'
                    if inferred:
                        options['weekly_paid_hours'] = inferred
                        state['weekly_scope'] = True
                if re.search(r'(?:공휴일|관공서공휴일)은유급휴일', source):
                    paid_days = [day for day in info['days'] if day in options.get('holiday_dates', [])
                                 and by_date.get(day, {}).get('work_minutes', 0) == 0
                                 and date.fromisoformat(day).weekday() < 5]
                    if paid_days:
                        options['other_paid_hours'] = str(8*len(paid_days))
                        state['other_scope'] = True
            if not state.get('weekly_scope'):
                options['weekly_paid_hours'] = {}
                assumptions.append('주휴 유급시간은 확인 전이라 합계에서 제외했습니다.')
                unknown.append('주휴 유급시간')
            if not state.get('other_scope'):
                options['other_paid_hours'] = '0'
                assumptions.append('유급휴일 유급시간은 확인 전이라 합계에서 제외했습니다.')
                unknown.append('유급휴일 유급시간')
            options['paid_hours_confirmed'] = True
        state['assumed_fields'] = sorted(assumed)
        state['assumptions'] = assumptions
        state['key_unknown'] = unknown[0] if unknown else None
    pending, questions = [], []
    for field,message in state.get('answer_errors',{}).items():
        pending.append(field);questions.append(message)
    is_ocr = any(s.get('extraction_method') == 'ocr' for s in sheets)
    if is_ocr and re.search(r'판독\s*확인|OCR\s*확인', answer or question, re.I):
        state['ocr_confirmed'] = not bool(re.search(r'아니|아님|않|못|취소|하지\s*마|안\s*했', answer or question))
    if is_ocr and not state.get('ocr_confirmed'):
        pending.append('ocr'); questions.append('이미지/OCR 판독값의 날짜·이름·출퇴근·휴게·시급을 원본과 대조해 주세요. 일치하면 판독 확인이라고 답해 주세요. 다르면 선명한 원본을 다시 올려주세요.')
    if not options.get('hourly_wage'):
        pending.append('rate'); questions.append('계산에 사용할 통상시급을 알려주세요. 예: 시급 12,000원. 문서에 서로 다른 시급이 있으면 대상 기간도 확인해 주세요.')
    if options.get('premium_applies') is None:
        pending.append('premium'); questions.append('일반 근로시간제의 성인 근로자이고 상시 근로자 5인 이상 사업장인가요?')
    if not options.get('holidays_confirmed'):
        pending.append('holidays'); questions.append('기간 중 실제 휴일 날짜를 알려주세요. 예: 휴일 날짜: 2026-12-20, 2026-12-25, 2026-12-27. 없으면 휴일 날짜 없음이라고 답해 주세요.')
    if not options.get('paid_hours_confirmed'):
        pending.append('paid'); questions.append('주휴수당과 유급휴일 자체 임금을 포함할까요? 포함하면 예: 주휴는 각 주 8시간씩, 유급휴일은 총 8시간. 제외하면 주휴·유급휴일은 제외라고 답해 주세요.')
    state['options'] = options
    state['pending'] = pending
    result = engine.calculate_roster(path, '', {**options, 'worker_name': name}, sheets=sheets)
    provisional_paid = False
    if (result.get('status') == 'missing_input' and not options.get('paid_hours_confirmed')
            and options.get('hourly_wage') and options.get('premium_applies') is not None
            and options.get('holidays_confirmed') and not result.get('data', {}).get('record_issues')):
        # Show the computable base and premiums now; treat unknown paid hours as
        # zero only for this explicitly provisional estimate and ask together.
        provisional_options = {**options, 'weekly_paid_hours': {}, 'other_paid_hours': '0',
                               'paid_hours_confirmed': True, 'worker_name': name}
        provisional = engine.calculate_roster(path, '', provisional_options, sheets=sheets)
        if provisional.get('status') == 'success':
            result['data'].update(provisional['data'])
            result['data']['provisional_paid_defaults'] = ['주휴 유급시간', '유급휴일 시간']
            result['data']['assumptions'] = list(provisional['data'].get('assumptions', [])) + [
                '주휴·유급휴일 시간은 미확인이라 0시간으로 둔 잠정 계산이며, 지급 대상이 없다는 판단은 아닙니다.']
            provisional_paid = True
    if result.get('data'):
        result['data']['worker_id'] = state['worker_ref']
        import_module('3_analytics.work_records').bind_worker(
            result['data'].get('work_records') or {}, state['worker_ref'])
        result['data']['hourly_wage'] = options.get('hourly_wage')
        result['data']['input_basis'] = '문서 기재값과 추가 답변에 따른 조건부 예상액. 원본 대조 필요.'
        result['data']['rate_from_document'] = bool(info['options'].get('hourly_wage') and not state.get('rate_from_answer'))
        result['data']['rate_evidence'] = info['rate_evidence'][:3]
        if assume_modifiers:
            result['data']['assumptions'] = [*result['data'].get('assumptions', []), *state['assumptions']]
            result['data']['key_unknown'] = state['key_unknown']
    if result['status'] == 'missing_input':
        if result['data'].get('record_issues'):
            questions = result['data']['record_issues'] + questions
            if not options.get('overnight_confirmed'):
                questions.insert(0, '자정을 넘는 근무는 다음날 퇴근인가요? 맞으면 다음날 퇴근이 맞아요라고 답해 주세요. 시각·휴게 표기도 원본과 대조해 주세요.')
        elif questions:
            result['missing_inputs'] = questions
    if questions and result['status'] != 'error':
        result['status'] = 'missing_input'; result['missing_inputs'] = list(dict.fromkeys(questions))
        if not provisional_paid:
            result['data'].pop('expected_amount', None)
    return result, state
