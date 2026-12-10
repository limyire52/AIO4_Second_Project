"""Versioned, name-free work records for M1 consumers. No legal judgment/network.

Public Tool: parse_work_records(file_path, file_id=None, identity_key=None).
Pass a server-only session key for stable pseudonyms; absent keys are ephemeral.
Unknown fields are null, never zero. Failed rows remain as incomplete records.
"""
from copy import deepcopy
from importlib import import_module
from pathlib import Path
import hashlib
import hmac
import re
import secrets

VERSION = '1.0'


def record_identity(worker, source, day):
    return 'record_'+hashlib.sha256(str((worker,source,day)).encode()).hexdigest()[:20]


def bind_worker(data, worker_id):
    """Keep record IDs stable when the conversation applies its session identity."""
    mapping = {}
    for record in data.get('records', []):
        if record['worker_id'] is not None:
            old = record['record_id']
            record['worker_id'] = worker_id
            record['record_id'] = record_identity(worker_id,record['source'],record['date'])
            mapping[old] = record['record_id']
    for issue in data.get('issues', []):
        issue['record_id'] = mapping.get(issue.get('record_id'),issue.get('record_id'))


def normalize(observations, sheets, *, source_format, worker_id, hourly_wage=None, file_id=None, diagnostics=()):
    """Convert internal observations without exposing source cell text or names."""
    records, issues = [], []
    names = import_module('3_analytics.office_readers').worker_names(sheets)
    def safe_label(value):
        if value is None: return None
        for name in sorted(names,key=len,reverse=True): value=value.replace(name,'[이름]')
        return value
    lookup = {s['part']: s for s in sheets}
    block_lookup = {(s['part'], r['row']): i for i,(s,r) in enumerate(
        ((s,r) for s in sheets for r in s['rows']),1)}
    for event in observations:
        source = event['source']; sheet = lookup.get(source.get('part'), {})
        row_number = source.get('row')
        if row_number is None and source.get('cell'):
            row_number = int(re.search(r'\d+', source['cell'])[0])
        row = next((r for r in sheet.get('rows',[]) if r['row']==row_number),{})
        basis = sheet.get('location_basis','office_block')
        page = row.get('source_page')
        location = dict(file_id=file_id, source_format=source_format, location_basis=basis,
            page=page if basis in ('pdf_page','image') else None,
            block=page or block_lookup.get((source.get('part'),row_number)) if basis=='office_block' else None,
            sheet=safe_label(sheet.get('name')) if source_format=='xlsx' else None,
            part=source.get('part'), row=row_number,
            cell=source.get('cell') if source_format=='xlsx' else None,
            column=re.sub(r'\d','',source['cell']) if source.get('cell') else None,
            coordinate_basis=None, box=None)
        record = event.get('record') or {}
        code = event.get('code')
        reasons = [] if not code else [code]
        method = sheet.get('extraction_method','text')
        if method=='ocr': reasons.append('ocr_verification_required')
        if hourly_wage is None: reasons.append('missing_hourly_wage')
        if code=='missing_worker': worker = None
        else: worker = worker_id
        rate = None if code=='missing_worker' else hourly_wage
        if rate is None and 'missing_hourly_wage' not in reasons: reasons.append('missing_hourly_wage')
        item = dict(record_id=record_identity(worker,location,record.get('date',event.get('date'))),
            worker_id=worker, date=record.get('date',event.get('date')),
            check_in=record.get('check_in'), check_out=record.get('check_out'),
            check_out_day_offset=record.get('check_out_day_offset',0 if record.get('off') else None),
            breaks=deepcopy(record.get('breaks')) if record else None,
            off=record.get('off'), work_minutes=record.get('work_minutes'), night_minutes=record.get('night_minutes'),
            hourly_wage=rate, source=location, extraction_method=method,
            status='incomplete' if code else 'needs_review' if method=='ocr' else 'parsed',
            needs_review=True, review_reasons=list(dict.fromkeys(['source_verification_required',*reasons])),
            missing_fields=(['worker_id'] if code=='missing_worker' else []) +
                ([k for k in ('date','check_in','check_out','breaks') if item_missing(record,k,event)] if code else []) +
                (['hourly_wage'] if rate is None else []))
        # Missing fields mean unresolved parsed values, not a legal finding that
        # the original document omits them (a damaged value is unresolved too).
        records.append(item)
        for reason in reasons:
            issues.append(dict(code=reason, record_id=item['record_id'], source=deepcopy(location),
                message={'missing_worker':'근무기록의 대상자를 확인해 주세요.',
                    'unparsed_shift':'날짜·출퇴근·휴게를 판독하지 못했습니다. 원본 확인이 필요합니다.',
                    'ocr_verification_required':'OCR 판독값을 원본과 대조해 주세요.',
                    'missing_hourly_wage':'계산에 사용할 시급을 확인해 주세요.'}[reason]))
    for sheet in sheets:
        for message in sheet.get('read_issues',[]):
            # Reader messages are fixed diagnostics, never raw source text.
            issues.append(dict(code='reader_review_required',record_id=None,source=dict(file_id=file_id,
                source_format=source_format,part=sheet['part']),message=message))
    if diagnostics:
        # Do not copy exception text or raw cells into the public result.
        # Valid rows remain visible, but table-wide ambiguity blocks completeness.
        issues.append(dict(code='record_review_required',record_id=None,
            source=dict(file_id=file_id,source_format=source_format),
            message='근무기록의 누락·대상·날짜·중복 열 또는 중복 행을 원본과 대조해 주세요.'))
        for record in records:
            if 'record_review_required' not in record['review_reasons']:
                record['review_reasons'].append('record_review_required')
            if record['status']=='parsed': record['status']='needs_review'
    return dict(schema_version=VERSION,source_format=source_format,records=records,issues=issues,
        complete=bool(records) and not any(r['status']=='incomplete' for r in records)
                 and not any(s.get('read_issues') for s in sheets) and not bool(diagnostics),
        needs_review=True,external_llm_used=False,legal_judgment_performed=False)


def item_missing(record, key, event):
    return record.get(key, event.get('date') if key=='date' else None) is None


def parse_work_records(file_path, file_id=None, identity_key=None):
    """Return the common Tool envelope. Does not calculate wages or infer ownership."""
    data = dict(schema_version=VERSION,source_format=None,records=[],issues=[],complete=False,
        needs_review=True,external_llm_used=False,legal_judgment_performed=False)
    def response(status, missing=(), error=None):
        return dict(status=status,data=data,sources=[],missing_inputs=list(missing),error=error)
    try:
        path=Path(file_path)
        readers=import_module('3_analytics.roster_readers')
        engine=import_module('3_analytics.roster_payroll')
        dialogue=import_module('3_analytics.roster_conversation')
        sheets=readers.read_roster(path)
        fmt=path.suffix.lower().lstrip('.')
        if fmt in ('png','jpg','jpeg'): fmt='image'
        key=identity_key.encode() if identity_key is not None else secrets.token_bytes(32)
        names=readers.office.worker_names(sheets)
        unbound=[]
        engine._records(sheets,object(),engine.Options(),observations=unbound)
        initial=normalize(unbound,sheets,source_format=fmt,worker_id=None,file_id=file_id)
        all_records, all_issues = initial['records'], initial['issues']
        seen = {record['record_id'] for record in all_records}
        for name in sorted(names):
            info=dialogue.document_info(sheets,name)
            options=engine.Options.model_validate({**info['options'],'worker_name':name})
            events=[]
            _, diagnostics=engine._records(sheets,name,options,observations=events)
            worker='worker_'+hmac.new(key,name.encode(),hashlib.sha256).hexdigest()[:20]
            normalized=normalize(events,sheets,source_format=fmt,worker_id=worker,
                hourly_wage=info['options'].get('hourly_wage'),file_id=file_id,diagnostics=diagnostics)
            for record in normalized['records']:
                if record['record_id'] not in seen: all_records.append(record);seen.add(record['record_id'])
            all_issues.extend(normalized['issues'])
        unique={str(issue):issue for issue in all_issues}
        data.update(source_format=fmt,records=all_records,issues=list(unique.values()),
            complete=bool(all_records) and not any(r['status']=='incomplete' for r in all_records)
                and not any(i['code'] in ('reader_review_required','record_review_required') for i in unique.values()))
        if not names:
            return response('missing_input',['이름 열과 근무표 구조를 확인해 주세요.'])
        if not data['complete'] or any(r['missing_fields'] or r['extraction_method']=='ocr' for r in all_records):
            return response('missing_input',['누락·확인 필요 항목과 원문 위치를 확인해 주세요.'])
        return response('success')
    except Exception:
        return response('error',error='근무표 형식·판독 환경을 확인해 주세요. 원문은 외부로 전송하지 않았습니다.')
