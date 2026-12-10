"""M1-facing, explicit person/period/item payroll Tool. No Agent or network."""
from decimal import Decimal, ROUND_HALF_UP, localcontext
from importlib import import_module
from pathlib import Path
import hashlib
import hmac
import secrets

ITEMS = {
    'total': ('기간 총임금', 'base_plus_premiums_and_confirmed_paid', '기본분 + 연장·야간·휴일 가산분 + 확인된 유급분'),
    'base': ('순근무 기본분', 'base_only', '시급 × 순근무시간'),
    'overtime_premium': ('연장 가산분', 'premium_only', '시급 × 연장시간 × 0.5'),
    'overtime_pay': ('연장근로 임금', 'base_plus_premium', '시급 × 연장시간 + 연장 가산분'),
    'night_premium': ('야간 가산분', 'premium_only', '시급 × 야간시간 × 0.5'),
    'holiday_premium': ('휴일 가산분', 'premium_only', '시급 × (휴일 8시간 이내 × 0.5 + 초과시간 × 1)'),
    'holiday_pay': ('휴일근로 임금', 'base_plus_premium', '시급 × 휴일근무시간 + 휴일 가산분'),
    'weekly_paid': ('확인된 주휴분', 'confirmed_paid_hours', '시급 × 확인된 주휴 유급시간'),
    'other_paid': ('확인된 기타 유급분', 'confirmed_paid_hours', '시급 × 확인된 기타 유급시간'),
}


def calculate_work_pay(file_path, person, start_date, end_date, items, conditions=None,
                       *, file_id=None, identity_key=None):
    """Common Tool envelope; amounts exist only on success.

    person = {'name': server_only_name} OR {'worker_id': parse_work_records_id}.
    start/end are required ISO dates. Conditions are existing Options excluding
    worker_name/start_date/end_date, plus the explicit boolean ocr_confirmed.
    Multiple requested items are separate views, never implicitly added together.
    """
    data = dict(schema_version='1.0',calculations=[],external_llm_used=False,estimate=True)
    def response(status, missing=(), error=None):
        return dict(status=status,data=data,sources=[],missing_inputs=list(missing),error=error)
    try:
        if (not isinstance(person,dict) or len(person)!=1 or
                next(iter(person)) not in ('name','worker_id') or
                not isinstance(next(iter(person.values())),str) or not next(iter(person.values())).strip()):
            return response('missing_input',['대상자 이름 또는 익명 직원 ID 하나를 지정하세요.'])
        if (not isinstance(items,list) or not items or any(not isinstance(i,str) or i not in ITEMS for i in items)
                or len(set(items))!=len(items)):
            return response('error',error='계산 항목은 지원 목록에서 중복 없이 하나 이상 선택하세요.')
        if 'total' in items and len(items)!=1:
            return response('error',error='total은 다른 항목과 함께 요청하지 마세요. 총액과 세부 금액의 중복을 방지합니다.')
        if not isinstance(start_date,str) or not isinstance(end_date,str):
            return response('missing_input',['시작일·종료일을 YYYY-MM-DD 문자열로 함께 전달하세요.'])
        if conditions is not None and not isinstance(conditions,dict):
            return response('error',error='conditions는 계산 조건 객체여야 합니다.')
        supplied=dict(conditions or {})
        if {'worker_name','start_date','end_date'} & supplied.keys():
            return response('error',error='사람과 기간은 전용 인자로 전달하세요. conditions에서 덮어쓸 수 없습니다.')
        ocr_confirmed=supplied.pop('ocr_confirmed',False)
        if not isinstance(ocr_confirmed,bool):
            return response('error',error='ocr_confirmed는 확인된 참/거짓 값이어야 합니다.')
        engine=import_module('3_analytics.roster_payroll')
        # Reject unknown fields before opening any file; never echo input values.
        engine.Options.model_validate(supplied)
        if identity_key is not None and (not isinstance(identity_key,str) or not identity_key):
            return response('error',error='identity_key는 서버 내부의 비어 있지 않은 문자열이어야 합니다.')
        if 'worker_id' in person and not identity_key:
            return response('missing_input',['익명 직원 ID를 발급할 때 사용한 서버 내부 identity_key가 필요합니다.'])
        readers=import_module('3_analytics.roster_readers')
        dialogue=import_module('3_analytics.roster_conversation')
        common=import_module('3_analytics.work_records')
        path=Path(file_path);sheets=readers.read_roster(path)
        names=readers.office.worker_names(sheets)
        key=identity_key.encode() if identity_key else secrets.token_bytes(32)
        def worker_ref(name):
            return 'worker_'+hmac.new(key,name.encode(),hashlib.sha256).hexdigest()[:20]
        matches=[n for n in names if (n==person['name'].strip() if 'name' in person else worker_ref(n)==person['worker_id'])]
        if len(matches)!=1:
            return response('missing_input',['원본에서 대상자를 한 명으로 선택하지 못했습니다. 이름·직원 ID와 문서를 확인하세요.'])
        name=matches[0];worker=worker_ref(name)
        inferred=dialogue.document_info(sheets,name)['options']
        options={**inferred,**supplied,'worker_name':name,'start_date':start_date,'end_date':end_date}
        result=engine.calculate_roster(path,'',options,sheets=sheets)
        parsed=result['data']
        evidence=parsed.get('work_records') or {}
        for record in evidence.get('records',[]): record['source']['file_id']=file_id
        for issue in evidence.get('issues',[]): issue['source']['file_id']=file_id
        common.bind_worker(evidence,worker)
        data.update(worker_id=worker,period=parsed.get('period'),work_records=evidence,
            hourly_wage=options.get('hourly_wage'),assumptions=parsed.get('assumptions',[]),requested_items=list(items))
        if result['status']!='success':
            return response(result['status'],result['missing_inputs'],result['error'])
        if any(s.get('extraction_method')=='ocr' for s in sheets) and not ocr_confirmed:
            return response('missing_input',['OCR 판독값을 원본과 대조한 뒤 ocr_confirmed를 설정하세요.'])
        with localcontext() as ctx:
            ctx.prec=80
            rate=engine._number(options['hourly_wage'],Decimal('1000000000'));parts={k:Decimal(v) for k,v in parsed['components'].items()}
            amounts={**parts,'total':sum(parts.values()),
                'overtime_premium':parts['overtime'],'overtime_pay':rate*parsed['minutes']['overtime']/60+parts['overtime'],
                'night_premium':parts['night'],'holiday_premium':parts['holiday'],
                'holiday_pay':rate*parsed['minutes']['holiday']/60+parts['holiday']}
            for item in items:
                label,basis,formula=ITEMS[item];exact=amounts[item]
                data['calculations'].append(dict(item=item,label=label,amount_basis=basis,formula=formula,
                    expected_amount=int(exact.quantize(Decimal(1),rounding=ROUND_HALF_UP)),exact_amount=str(exact),unit='원'))
        data['can_sum_items']=False
        data['overlap_note']='항목은 각각의 조회 결과입니다. 기본분·가산분의 중복 가능성이 있으므로 합산하지 마세요. 전체 합계는 total로 별도 요청하세요.'
        if len(items)==1: data['expected_amount']=data['calculations'][0]['expected_amount']
        return response('success')
    except Exception:
        return response('error',error='계산 요청의 형식·파일·판독 환경을 확인하세요. 원문과 이름은 외부로 전송하지 않았습니다.')
