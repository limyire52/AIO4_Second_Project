"""Exact roster header aliases, shared by readers, selection and calculation.

Normalize header spelling only, never names, values, units or source text.
Substring/fuzzy matching is deliberately excluded (e.g. 근무자 수 is not a name).
"""
import re
import unicodedata

ALIASES = {
    'name': {'이름','성명','직원명','근로자명','근무자','근로자성명','근무자명'},
    'date': {'날짜','일자','근무일','근무일자'},
    'in': {'출근','출근시간','출근시각'},
    'out': {'퇴근','퇴근시간','퇴근시각'},
    'break': {'휴게','휴게시간','휴게시각','휴식시간'},
    'rate': {'시급','시급(원)','통상시급','통상시급(원)'},
}


def header_role(value):
    compact = re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(value))).strip(':：')
    return next((role for role, labels in ALIASES.items() if compact in labels), None)
