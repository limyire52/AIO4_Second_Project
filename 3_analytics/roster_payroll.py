"""Local-only named roster selection and conditional wage estimates.

Names live only in this call's memory and the token-protected uploaded original.
No LLM, network, name cache or name-bearing logs are used here.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta
from decimal import Decimal, ROUND_HALF_UP, localcontext
from importlib import import_module
from pathlib import Path
import re
import secrets

from pydantic import BaseModel, ConfigDict, Field, ValidationError

office = import_module('3_analytics.office_readers')
header_role = import_module('3_analytics.roster_headers').header_role
D = Decimal
DAY = re.compile(r'(?<![\d:])(?:(\d{4})\s*[년./-]\s*)?(\d{1,2})\s*[월./-]\s*(\d{1,2})(?:\s*일)?(?![\d:])')
CLOCK = r'(?:익일\s*|다음날\s*)?(?:[01]?\d|2[0-3]|24):[0-5]\d'
RANGE = re.compile(r'('+CLOCK+r')\s*[~∼〜–—-]\s*('+CLOCK+r')')
OFF = re.compile(r'^(?:휴무|휴일|비번|OFF|-)\s*$', re.I)


class Options(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    worker_name: str = Field(default='', max_length=100)
    hourly_wage: str = Field(default='', max_length=30)
    record_type: str = Field(default='planned', pattern=r'^(planned|actual)$')
    inputs_confirmed: bool = False
    premium_applies: bool | None = None
    holiday_dates: list[str] = Field(default_factory=list, max_length=366)
    holidays_confirmed: bool = False
    overnight_confirmed: bool = False
    # Explicit paid entitlement hours, never inferred from attendance alone.
    weekly_paid_hours: dict[str, str] = Field(default_factory=dict, max_length=366)
    other_paid_hours: str = Field(default='0', max_length=30)
    paid_hours_confirmed: bool = False
    start_date: str | None = Field(default=None, max_length=10)
    end_date: str | None = Field(default=None, max_length=10)
    paid_period_confirmed: bool = False


def _number(value, maximum):
    if not isinstance(value, str) or len(value) > 30 or not re.fullmatch(r'(?:\d+|\d{1,3}(?:,\d{3})+)(?:\.\d{1,4})?', value):
        raise ValueError('숫자 형식을 확인하세요.')
    number = D(value.replace(',', ''))
    if not 0 <= number <= maximum:
        raise ValueError('숫자 범위를 확인하세요.')
    return number


def _cell(row, col):
    cell = row['cells'].get(col, {})
    if cell.get('formula'):
        raise ValueError('수식 셀은 검증된 값으로 변환한 뒤 업로드하세요.')
    return str(cell.get('value', '')).strip()


def _day(value, year):
    match = DAY.search(str(value))
    if not match:
        return None
    y, m, d = match.groups()
    if not y and not year:
        raise ValueError('날짜에 연도를 기재하세요.')
    return date(int(y or year), int(m), int(d)).isoformat()


def _minute(value):
    explicit = bool(re.search('익일|다음날', value))
    h, m = map(int, re.sub('익일|다음날', '', value).strip().split(':'))
    if h == 24 and m != 0:
        raise ValueError('24:00 이외의 24시 표기는 지원하지 않습니다.')
    return (h*60+m) % 1440, explicit or h == 24


def _shift(text, day, source, overnight_confirmed):
    if OFF.fullmatch(text):
        return dict(date=day, work_minutes=0, night_minutes=0, check_in=None, check_out=None,
                    breaks=[], off=True, source=source)
    ranges = list(RANGE.finditer(text))
    if not ranges:
        raise ValueError('빈 근무 셀·해석할 수 없는 근무 기호가 있습니다.')
    start, explicit_start = _minute(ranges[0][1])
    end, explicit_end = _minute(ranges[0][2])
    if explicit_start or start == end:
        raise ValueError('출근·퇴근의 날짜를 명확히 기재하세요.')
    crosses = explicit_end or end < start
    if crosses and not overnight_confirmed:
        raise ValueError('자정을 넘는 근무의 익일 퇴근·휴게시간을 확인하세요.')
    end += 1440 if crosses else 0
    if not 0 < end-start <= 1440:
        raise ValueError('하루 근무 구간은 24시간 이하여야 합니다.')
    tail = text[ranges[0].end():]
    if len(ranges) == 1 and not re.search(r'휴게\s*(?:없음|0\s*분)|휴게시간\s*0', tail):
        raise ValueError('휴게 구간 또는 휴게 없음·0분을 명시하세요.')
    if len(ranges) > 1 and not re.search(r'휴게|휴식|쉬는', tail):
        raise ValueError('여러 시간 구간의 근무·휴게 구분을 확인하세요.')
    residue = RANGE.sub('', text)
    residue = re.sub(r'휴게시간|휴게|휴식|쉬는시간|없음|0\s*분|익일|다음날', '', residue)
    if re.sub(r'[\s()\[\],:;/]', '', residue):
        raise ValueError('지원하지 않는 근무·휴가 표기가 있습니다. 원본을 확인하세요.')
    breaks = []
    for match in ranges[1:]:
        left, left_next = _minute(match[1]); right, right_next = _minute(match[2])
        if left_next or left < start:
            left += 1440
        if right_next or right <= (left % 1440):
            right += 1440
        if right < left:
            right += 1440
        if not start <= left < right <= end:
            raise ValueError('휴게 구간이 근무 구간 밖에 있습니다.')
        breaks.append((left, right))
    breaks.sort()
    if any(a[1] > b[0] for a, b in zip(breaks, breaks[1:])):
        raise ValueError('휴게 구간이 겹칩니다.')
    intervals, cursor = [], start
    for left, right in breaks:
        intervals.append((cursor, left)); cursor = right
    intervals.append((cursor, end))
    night = sum(max(0, min(right, hi)-max(left, lo)) for left, right in intervals
                for lo, hi in ((0, 360), (1320, 1800), (2760, 2880)))
    return dict(date=day, check_in=f'{start//60:02d}:{start%60:02d}',
                check_out=f'{(end%1440)//60:02d}:{end%60:02d}', check_out_day_offset=end//1440,
                breaks=[dict(start_minutes=a, end_minutes=b) for a, b in breaks], off=False,
                work_minutes=sum(b-a for a, b in intervals), night_minutes=night, source=source)


def _unnamed_work_row(row, vertical, date_cols):
    """Detect unbound work data without guessing who owns it.

    An explicit horizontal break continuation is not a new person's shift.
    Blank separators and prose notes are not work records either.
    """
    def value(col):
        return str(row['cells'].get(col, {}).get('value', '')).strip()

    if vertical.get('date') and vertical.get('in') and vertical.get('out'):
        return bool(DAY.search(value(vertical['date'])) or
                    any((value(vertical[key]) and header_role(value(vertical[key])) not in ('in', 'out')) or
                        row['cells'].get(vertical[key], {}).get('formula')
                        for key in ('in', 'out')))
    for col in date_cols:
        cell = row['cells'].get(col, {})
        text = value(col)
        if re.match(r'^\(?\s*휴게', text):
            continue
        if cell.get('formula') or RANGE.search(text) or (text and OFF.fullmatch(text)):
            return True
    return False


def _records(sheets, name, options, observations=None):
    records, issues = [], []
    for sheet in sheets:
        if sheet.get('notes_only'): continue
        values = [str(c['value']) for row in sheet['rows'] for c in row['cells'].values() if not c.get('formula')]
        years = set(re.findall(r'(?<!\d)(\d{4})\s*년', '\n'.join(values)))
        year = next(iter(years)) if len(years) == 1 else sheet.get('year')
        name_col, date_cols, vertical = None, {}, {}
        rows = sheet['rows']
        for index, row in enumerate(rows):
            headers = {col: str(c['value']).strip() for col, c in row['cells'].items()}
            for col, label in headers.items():
                if header_role(label) == 'name':
                    name_col = col
                    vertical = {role: next((k for k, v in headers.items() if header_role(v) == role), None)
                                for role in ('date', 'in', 'out', 'break')}
                    for role in ('name', 'date', 'in', 'out', 'break'):
                        if sum(header_role(v) == role for v in headers.values()) > 1:
                            issues.append('같은 의미의 열 제목이 중복됩니다. 사용할 열을 하나로 정리해 주세요.')
            candidate = {}
            for col in headers:
                try:
                    day = _day(_cell(row, col), year)
                    if day:
                        candidate[col] = day
                except ValueError:
                    if DAY.search(headers[col]):
                        issues.append('잘못되거나 연도가 없는 날짜 머리글이 있습니다. 날짜를 YYYY-MM-DD로 입력하세요.')
                    continue
            if len(candidate) >= 2:
                date_cols = candidate
            if name_col is None:
                continue
            person = _cell(row, name_col)
            if not person and _unnamed_work_row(row, vertical, date_cols):
                # May belong to the selected worker (including merged names).
                # Preserve parsed rows but never publish an incomplete total.
                issues.append(f"{row['row']}행: 이름이 비어 있는 근무기록이 있습니다. 대상자를 행마다 명시하고 병합된 이름 칸을 확인해 주세요. 총액은 계산하지 않았습니다.")
                if observations is not None:
                    try:
                        unbound_date = _day(_cell(row,vertical['date']),year) if vertical.get('date') else None
                    except (ValueError,KeyError,TypeError):
                        unbound_date = None
                    observations.append(dict(record=None, source=dict(part=sheet['part'], row=row['row']), date=unbound_date, code='missing_worker'))
            if person != name:
                continue
            day = None
            try:
                if vertical.get('date') and vertical.get('in') and vertical.get('out'):
                    day = _day(_cell(row, vertical['date']), year)
                    if day is None:
                        raise ValueError('날짜를 확인하세요.')
                    text = _cell(row, vertical['in'])+'-'+_cell(row, vertical['out'])
                    rest = _cell(row, vertical['break']) if vertical.get('break') else ''
                    text += ' (휴게 '+rest+')'
                    record = _shift(text, day, dict(part=sheet['part'], row=row['row']), options.overnight_confirmed)
                    records.append(record)
                    if observations is not None: observations.append(dict(record=record, source=record['source'], code=None))
                elif date_cols:
                    for col, day in date_cols.items():
                        text = _cell(row, col)
                        if (not OFF.fullmatch(text) and '휴게' not in text and index+1 < len(rows)
                                and not _cell(rows[index+1], name_col)):
                            continuation = _cell(rows[index+1], col)
                            if continuation:
                                text += ' '+continuation
                        source = dict(part=sheet['part'], cell=row['cells'].get(col, {}).get('ref'), row=row['row'])
                        try:
                            record = _shift(text, day, source, options.overnight_confirmed)
                            records.append(record)
                            if observations is not None: observations.append(dict(record=record, source=source, code=None))
                        except (ValueError, KeyError, TypeError):
                            issues.append('대상자의 근무 셀·휴게·날짜·수식 또는 익일 퇴근을 확인하세요. 읽지 못한 행이 있어 총액을 계산하지 않았습니다.')
                            if observations is not None: observations.append(dict(record=None, source=source, date=day, code='unparsed_shift'))
                else:
                    raise ValueError('날짜 열 또는 날짜·출근·퇴근 머리글을 찾지 못했습니다.')
            except (ValueError, KeyError, TypeError):
                # No cell text or person name in diagnostics.
                issues.append('대상자의 근무 셀·휴게·날짜·수식 또는 익일 퇴근을 확인하세요. 읽지 못한 행이 있어 총액을 계산하지 않았습니다.')
                if observations is not None:
                    observations.append(dict(record=None, source=dict(part=sheet['part'], row=row['row']), date=day, code='unparsed_shift'))
    records.sort(key=lambda r: r['date'])
    if len({r['date'] for r in records}) != len(records):
        issues.append('같은 사람·날짜의 기록이 여러 개입니다. 동명이인·중복 시트·분할근무를 구분하세요.')
    return records, list(dict.fromkeys(issues))


def _amounts(records, rate, options):
    holidays = {date.fromisoformat(d).isoformat() for d in options.holiday_dates}
    nonholiday_regular = defaultdict(int)
    total = dict(base=D(0), overtime=D(0), night=D(0), holiday=D(0), weekly_paid=D(0), other_paid=D(0))
    minutes = dict(work=0, overtime=0, night=0, holiday=0)
    for record in records:
        day = date.fromisoformat(record['date'])
        week = (day-timedelta(days=day.weekday())).isoformat()
        work, night = record['work_minutes'], record['night_minutes']
        holiday = day.isoformat() in holidays
        overtime = 0
        if not holiday:
            regular = min(work, 480)
            weekly_extra = max(0, nonholiday_regular[week]+regular-2400) - max(0, nonholiday_regular[week]-2400)
            overtime = max(0, work-480)+weekly_extra
            nonholiday_regular[week] += regular
        # Earlier uploaded days still contribute to weekly overtime context.
        # Only the requested shifts contribute money/minutes to this result.
        if options.start_date and not options.start_date <= record['date'] <= options.end_date:
            continue
        total['base'] += rate*work/60
        if options.premium_applies:
            total['overtime'] += rate*overtime/60*D('.5')
            total['night'] += rate*night/60*D('.5')
            if holiday:
                total['holiday'] += rate*(min(work, 480)*D('.5')+max(0, work-480))/60
        record.update(overtime_minutes=overtime, holiday=holiday)
        minutes['work'] += work; minutes['night'] += night
        minutes['overtime'] += overtime; minutes['holiday'] += work if holiday else 0
    represented_weeks = {(date.fromisoformat(r['date'])-timedelta(days=date.fromisoformat(r['date']).weekday())).isoformat()
                         for r in records if not options.start_date or options.start_date <= r['date'] <= options.end_date}
    for week, hours in options.weekly_paid_hours.items():
        start = date.fromisoformat(week)
        if options.start_date and week not in represented_weeks:
            continue
        if start.weekday() != 0 or week not in represented_weeks:
            raise ValueError('주휴 입력은 근무기록이 있는 주의 월요일 날짜로 지정하세요.')
        total['weekly_paid'] += rate*_number(hours, D(8))
    total['other_paid'] = rate*_number(options.other_paid_hours, D(744))
    exact = sum(total.values())
    return dict(expected_amount=int(exact.quantize(D(1), rounding=ROUND_HALF_UP)),
                exact_amount=str(exact), components={k: str(v) for k, v in total.items()}, minutes=minutes)


def calculate_roster(path, question, settings=None, *, sheets=None):
    """Return common Tool envelope, with no names, raw question, or source cell text."""
    data = dict(worker_id=None, records=[], external_llm_used=False, estimate=True)
    observations, parsed_sheets, record_diagnostics = [], [], []
    def response(status, missing=(), error=None):
        if parsed_sheets:
            fmt = Path(path).suffix.lower().lstrip('.')
            if fmt in ('png','jpg','jpeg'): fmt='image'
            data['work_records'] = import_module('3_analytics.work_records').normalize(
                observations, parsed_sheets, source_format=fmt, worker_id=data['worker_id'],
                hourly_wage=(settings or {}).get('hourly_wage') or None, diagnostics=record_diagnostics)
        return dict(status=status, data=data, sources=[], missing_inputs=list(missing), error=error)
    try:
        options = Options.model_validate(settings or {})
        if (options.start_date is None) != (options.end_date is None):
            return response('missing_input', ['시작일과 종료일을 함께 YYYY-MM-DD 형식으로 지정하세요.'])
        if options.start_date is not None:
            try:
                for day in (options.start_date, options.end_date):
                    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', day): raise ValueError
                    date.fromisoformat(day)
                if options.start_date > options.end_date: raise ValueError
            except ValueError:
                return response('missing_input', ['계산 기간의 날짜 형식·실제 날짜·시작일과 종료일 순서를 확인하세요.'])
        if sheets is None:
            sheets = import_module('3_analytics.roster_readers').read_roster(Path(path))
        parsed_sheets = sheets
        names = office.worker_names(sheets)
        mentioned = [n for n in names if re.search(r'(?<![가-힣A-Za-z])'+re.escape(n)+r'(?=$|[의은는이가을를님와과\s,.:!?])', question)]
        if options.worker_name:
            matches = [n for n in names if n == options.worker_name.strip()]
            if mentioned and set(mentioned) != set(matches):
                return response('missing_input', ['이름 입력란과 질문에서 지정한 대상이 다릅니다. 한 명으로 일치시켜 주세요.'])
        else:
            matches = mentioned
        if len(matches) != 1:
            return response('missing_input', ['대상 이름을 정확히 한 명 지정하세요. 이름·성명 열이 필요하며 동명이인은 별도 시트로 구분하세요.'])
        data['worker_id'] = 'worker_'+secrets.token_hex(4)
        records, issues = _records(sheets, matches[0], options, observations=observations)
        all_records = records
        if options.start_date:
            records = [r for r in all_records if options.start_date <= r['date'] <= options.end_date]
            observations = [event for event in observations
                            if not ((event.get('record') or {}).get('date') or event.get('date'))
                            or options.start_date <= ((event.get('record') or {}).get('date') or event.get('date')) <= options.end_date]
            data['period'] = dict(start_date=options.start_date,end_date=options.end_date,inclusive=True,
                basis='shift_start_date',selected_records=len(records),excluded_records=len(all_records)-len(records),
                weekly_context='uploaded_records')
        issues.extend(issue for sheet in sheets for issue in sheet.get('read_issues', []))
        record_diagnostics = issues
        data['records'] = records
        if options.start_date and not records:
            return response('missing_input', ['지정 기간에 읽을 수 있는 근무기록이 없습니다. 날짜 범위와 원본을 확인하세요.'])
        if issues or not records:
            data['record_issues'] = issues or ['대상자의 날짜별 근무기록을 읽지 못했습니다. 이름 열·날짜 열·출퇴근·휴게를 확인하세요.']
            return response('missing_input', issues or ['대상자의 날짜별 근무기록을 읽지 못했습니다. 이름 열·날짜 열·출퇴근·휴게를 확인하세요.'])
        data['record_type'] = options.record_type
        missing = []
        if options.start_date and not options.paid_period_confirmed and (
                any(_number(v,D(8)) > 0 for v in options.weekly_paid_hours.values()) or
                _number(options.other_paid_hours,D(744)) > 0):
            missing.append('주휴·기타 유급시간이 지정 기간에 해당하는 값인지 확인하고 paid_period_confirmed를 설정하세요.')
        if not options.hourly_wage:
            missing.append('확인한 통상시급을 입력하세요.')
        if not options.inputs_confirmed:
            missing.append('근무표의 대상·기간·시각·휴게와 통상시급을 확인하세요.')
        if options.premium_applies is None:
            missing.append('일반 근로시간제의 연장·야간·휴일 가산 적용 여부를 확인하세요.')
        if not options.holidays_confirmed:
            missing.append('기간 내 실제 휴일 날짜를 확인하세요. 토·일요일을 자동으로 휴일로 처리하지 않습니다.')
        if not options.paid_hours_confirmed:
            missing.append('주휴·기타 유급휴일 시간을 확인하세요. 0시간이면 합계에서 제외됩니다.')
        if missing:
            return response('missing_input', missing)
        rate = _number(options.hourly_wage, D('1000000000'))
        if rate == 0:
            raise ValueError('시급은 0보다 커야 합니다.')
        with localcontext() as ctx:
            ctx.prec = 80
            data.update(_amounts(all_records, rate, options))
        data['assumptions'] = [
            '사용자가 확인한 조건에 따른 세전 예상액. 법령 적용·위법 여부를 확정하지 않습니다.',
            '일반 근로시간제, 월~일 한 주, 1일 8시간·1주 40시간. 특례·탄력·선택근로제는 지원하지 않습니다.',
            '자정을 넘는 근무는 출근일에 귀속합니다. 휴일 경계의 적용은 별도 확인이 필요합니다.',
            '기본분은 실제 순근무시간 전체에 1배. 연장·야간 가산과 휴일 8시간 이내/초과 가산을 구분합니다.',
            '주휴·유급휴일은 확인하여 입력한 시간만 별도 합산합니다. 미입력·0시간은 지급 대상이 없다는 판정이 아닙니다.',
            '최종 합계만 원 단위 ROUND_HALF_UP. 공제·세금·기지급액은 반영하지 않습니다.',
            '주간 연장 산정에는 업로드된 기록만 사용합니다. 주 전체 누락 기록과 다른 사업장 기록은 별도 확인하세요.']
        return response('success')
    except ValidationError:
        return response('error', error='근무표 계산 설정의 형식·지원 범위를 확인하세요.')
    except Exception:
        # Parser exceptions may contain names and filenames. Never expose them.
        return response('error', error='근무표 구조·숫자·날짜·계산 조건을 확인하세요. XLSX의 이름·날짜·시각·휴게 열을 사용하세요.')
