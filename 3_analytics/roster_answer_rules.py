"""Bounded explicit-date and numeric-correction rules, never general NLU."""
from datetime import date
import re

DAY = r'(?:\d{4}-\d{2}-\d{2}|\d{4}\s*년\s*\d{1,2}\s*월\s*\d{1,2}\s*일)'
NUMBER = r'(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?'
ERRORS = {
    'period': '계산 시작일·종료일을 YYYY-MM-DD부터 YYYY-MM-DD까지 또는 YYYY-MM-DD 하루만으로 알려주세요.',
    'rate': '정정할 시급을 하나로 확정해 주세요. 예: 시급 15000원.',
    'weekly': '주휴 유급시간을 하나로 확정해 주세요. 예: 주휴는 각 주 4시간씩.',
    'other': '기타 유급휴일 시간을 하나로 확정해 주세요. 예: 유급휴일은 총 4시간.',
}


def _day(value):
    y,m,d=map(int,re.findall(r'\d+',value))
    return date(y,m,d).isoformat()


def explicit_period(text, options, errors):
    # Holiday date lists and dated weekly-paid inputs are separate concepts.
    scope=re.sub(r'(?:실제\s*)?휴일\s*날짜[^;\n]*','',text)
    scope=re.sub(r'주휴[^;\n]*\d{4}-\d{2}-\d{2}\s*=.*','',scope)
    dates=list(re.finditer(DAY,scope))
    intent=bool(dates and (re.search(r'하루|만|부터|까지|계산|기간|~|∼',scope) or scope.strip()==dates[0][0]))
    if not intent: return
    try:
        pair=re.search('('+DAY+r')\s*(?:부터|에서|~|∼|〜|-)\s*('+DAY+r')\s*(?:까지)?',scope)
        single=re.search('('+DAY+r')\s*(?:하루\s*만|하루|만)',scope)
        if pair and len(dates)==2:
            start,end=_day(pair[1]),_day(pair[2])
        elif len(dates)==1 and (single or not re.search(r'부터|까지|~|기간',scope)):
            start=end=_day(dates[0][0])
        else: raise ValueError
        if start>end or re.search(r'아니|말고|또는|혹은|취소|제외',scope): raise ValueError
        if (start,end)!=(options.get('start_date'),options.get('end_date')):
            options['paid_period_confirmed']=False
        options.update(start_date=start,end_date=end)
        errors.pop('period',None)
    except ValueError:
        errors['period']=ERRORS['period']


def numeric_corrections(text, errors):
    # Remove only an explicitly rejected number+unit, keeping the field label.
    # Both repeated-label and omitted-label corrections remain parseable:
    # '시급 12000원 말고 15000원' -> '시급 15000원'.
    cleaned=re.sub(NUMBER+r'\s*(?:원|시간)\s*(?:이|가|은|는)?\s*(?:아니라|아니고|말고)\s*','',text)
    patterns={
        'rate': r'(?:통상\s*)?시급[^;\n]*?(?=주휴|유급휴일|공휴일|$)',
        'weekly':r'주휴(?:수당)?[^,;\n]*(?=,|;|\n|$)',
        'other':r'(?:유급휴일|공휴일|성탄절)[^,;\n]*(?=,|;|\n|$)',
    }
    for key,pattern in patterns.items():
        parts=re.findall(pattern,cleaned)
        if not parts: continue
        fragment=' '.join(parts)
        unit='원' if key=='rate' else '시간'
        values=re.findall('('+NUMBER+r')\s*'+unit,fragment)
        negation=bool(re.search(r'아니|아님|않|말고|취소|모르|또는|혹은|인지',fragment))
        exclusion=key!='rate' and bool(re.search(r'제외|없음|미포함|빼',fragment))
        if negation or len(set(values))>1:
            errors[key]=ERRORS[key]
            # Stop the legacy parser from committing a rejected/ambiguous value.
            cleaned=re.sub(pattern,'',cleaned)
        elif len(values)==1 or exclusion:
            errors.pop(key,None)
    return cleaned
