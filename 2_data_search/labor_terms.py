"""근로현장 표현과 공식 검색에 사용할 쟁점·조문 후보."""
from __future__ import annotations

import re
import unicodedata
from typing import NamedTuple

from .law_api import LawAPI, field, rows

LABOR = "근로기준법"
LABOR_DECREE = "근로기준법 시행령"
MINIMUM_WAGE = "최저임금법"
MINIMUM_WAGE_DECREE = "최저임금법 시행령"
RETIREMENT = "근로자퇴직급여 보장법"
INJURY = "산업재해보상보험법"
INJURY_DECREE = "산업재해보상보험법 시행령"
FIXED_TERM = "기간제 및 단시간근로자 보호 등에 관한 법률"
FIXED_TERM_DECREE = "기간제 및 단시간근로자 보호 등에 관한 법률 시행령"
EMPLOYMENT_INSURANCE = "고용보험법"
EMPLOYMENT_INSURANCE_DECREE = "고용보험법 시행령"
EMPLOYMENT_INSURANCE_RULE = "고용보험법 시행규칙"
LABOR_LAWS = (LABOR, LABOR_DECREE, MINIMUM_WAGE, MINIMUM_WAGE_DECREE, RETIREMENT,
              INJURY, INJURY_DECREE, FIXED_TERM, FIXED_TERM_DECREE,
              EMPLOYMENT_INSURANCE, EMPLOYMENT_INSURANCE_DECREE, EMPLOYMENT_INSURANCE_RULE)


class Topic(NamedTuple):
    category: str
    everyday: str
    legal: str
    law: str
    articles: tuple[int, ...]
    aliases: tuple[str, ...]


TOPICS = (
    Topic("급여·수당", "월급이 밀림", "임금체불", LABOR, (43, 36),
          ("임금체불", "월급이밀", "월급밀", "월급을못", "월급못", "월급을안",
           "월급안", "급여가밀", "급여밀", "급여못", "임금미지급", "알바비안")),
    Topic("급여·수당", "야근비", "연장근로", LABOR, (56, 53, 50),
          ("야근", "야근비", "오버타임", "잔업", "초과근무", "연장근무", "연장근로", "연장수당", "시간외수당")),
    Topic("급여·수당", "밤근무 수당", "야간근로", LABOR, (56,),
          ("밤근무", "심야근무", "야간수당", "야간근무", "야간근로", "밤10시", "새벽근무")),
    Topic("급여·수당", "휴일에 일함", "휴일근로", LABOR, (56, 55),
          ("특근", "공휴일에일", "공휴일근무", "휴일에일", "휴일근무", "휴일근로", "휴일수당")),
    Topic("급여·수당", "기본 시급", "최저임금", MINIMUM_WAGE, (6, 5),
          ("최저임금", "최저시급", "시급이너무", "시급이적", "시급보장")),
    Topic("급여·수당", "주휴수당", "유급휴일", LABOR, (55, 18),
          ("주휴", "유급휴일", "일주일다채웠")),
    Topic("급여·수당", "회사 사정으로 쉼", "휴업수당", LABOR, (46,),
          ("휴업수당", "회사사정으로쉬", "회사사정으로일을못")),
    Topic("급여·수당", "밀린 월급 이자", "지연이자", LABOR, (37,),
          ("지연이자", "체불이자", "밀린월급이자", "미지급임금이자")),
    Topic("급여·수당", "최근 3개월 평균임금", "평균임금", LABOR, (2,), ("평균임금",)),
    Topic("급여·수당", "급여명세서", "임금명세서", LABOR, (48,),
          ("급여명세서", "월급명세서", "임금명세서", "급여내역서", "기본급")),
    Topic("급여·수당", "고정수당", "통상임금", LABOR, (56,),
          ("통상임금", "고정수당", "정기상여", "시간급통상임금")),
    Topic("근로시간·휴게", "쉬는 시간", "휴게시간", LABOR, (54,),
          ("쉴시간", "쉬는시간", "휴식시간", "점심시간", "밥시간", "쉬게안", "휴게시간")),
    Topic("근로시간·휴게", "일하는 시간", "근로시간", LABOR, (50, 53),
          ("근무시간", "일하는시간", "주52시간", "하루8시간", "대기시간", "근로시간")),
    Topic("근로시간·휴게", "연차", "연차 유급휴가", LABOR, (60, 61),
          ("연차", "월차", "유급휴가", "휴가못쓰")),
    Topic("근로계약", "일할 때 쓰는 계약서", "근로조건 명시", LABOR, (17,),
          ("근로계약", "고용계약", "알바계약", "계약서안", "계약서못", "계약서의", "근로조건")),
    Topic("근로계약", "수습기간", "수습 근로조건", LABOR, (17,), ("수습기간", "시용기간")),
    Topic("근로계약", "프리랜서로 계약", "근로자성", LABOR, (2,),
          ("프리랜서", "근로자성", "개인사업자로", "3.3%")),
    Topic("급여·수당", "전차금 상계", "전차금 상계의 금지", LABOR, (21,),
          ("전차금", "가불", "당겨쓰", "미리당겨", "선지급", "상계", "가지급")),
    Topic("근로계약", "알바 소개비", "중간착취의 배제", LABOR, (9,),
          ("소개비", "알선비", "취업알선", "중개수수료", "직업소개")),
    Topic("근로계약", "계약서 보관", "계약 서류의 보존", LABOR, (42,),
          ("계약서보관", "서류보관", "보관기간", "몇년보관")),
    Topic("근로시간·휴게", "태아 검진 시간", "태아검진 시간", LABOR, (),
          ("태아검진", "산전검진", "임산부검진")),
    Topic("산재·사고", "산재 재요양", "재요양", INJURY, (51,),
          ("재요양", "재수술", "다시수술", "추가치료")),
    Topic("근로계약", "계약직 2년 넘김", "기간제 사용기간", FIXED_TERM, (4, 5),
          ("기간제", "계약직전환", "무기계약전환", "2년넘", "2년초과", "기간의정함",
           "계속계약연장", "계약연장", "근로계약기간", "계약기간")),
    Topic("근로계약", "단시간 초과근로", "단시간근로자 초과근로", FIXED_TERM, (6,),
          ("단시간", "파트타임", "초과근로거부", "알바시간늘", "시간제알바")),
    Topic("급여·수당", "임금 소멸시효", "임금의 시효", LABOR, (49,),
          ("소멸시효", "임금시효", "3년전에못", "시효지나")),
    Topic("급여·수당", "월급 지급 주기", "임금 지급", LABOR, (43, 36),
          ("두달에한번", "매월1회", "월1회지급", "지급주기")),
    Topic("근로계약", "사장이 때림", "폭행의 금지", LABOR, (8,),
          ("사장이폭행", "직장폭행", "때려요", "때렸", "구타", "한테맞았")),
    Topic("근로시간·휴게", "감시·단속적 근로", "근로시간 적용 제외", LABOR, (63,),
          ("감시단속", "감시단속적", "격일제", "24시간격일")),
    Topic("급여·수당", "계약직 차별", "차별적 처우", FIXED_TERM, (8, 9),
          ("계약직차별", "정곰직과차별", "정곰직이랑차별", "정곰직보다", "동일노동",
           "단시간차별", "차별적처우")),
    Topic("근로계약", "회사에서 괴롭힘", "직장 내 괴롭힘", LABOR, (76,),
          ("직장내괴롭힘", "직장갑질", "상사가괴롭", "상사의폭언", "회사에서괴롭")),
    Topic("퇴직·해고", "갑자기 잘림", "해고", LABOR, (23, 26, 27, 28),
          ("해고", "잘렸", "잘랐", "나오지말", "그만나오", "짤렸", "회사에서잘")),
    Topic("퇴직·해고", "갑자기 잘렸을 때 받는 수당", "해고예고수당", LABOR, (26,),
          ("해고예고", "오늘부로나오지말", "오늘부터나오지", "내일부터나오지")),
    Topic("퇴직·해고", "퇴직금", "퇴직금", RETIREMENT, (8, 9, 4),
          ("퇴직금", "퇴직연금", "퇴직급여")),
    Topic("산재·사고", "일하다 다침", "업무상 재해", INJURY, (37, 40, 52),
          ("일하다다", "일하다가다", "근무중다", "작업중다", "산재", "업무상재해", "출퇴근사고")),
)

# 같은 조 번호의 가지 조문은 법령 XML의 조번호·가지번호와 따로 비교한다.
BRANCHED_ARTICLES = {"직장 내 괴롭힘": ((76, 2), (76, 3)), "태아검진 시간": ((74, 2),)}


def topic_articles(topic: Topic) -> tuple[tuple[int, int], ...]:
    return BRANCHED_ARTICLES.get(topic.legal) or tuple((number, 0) for number in topic.articles)


# 두 개념이 함께 나올 때만 특정 조문을 앞세운다. 표현 하나를 별칭으로 외우는 대신
# '누가(무엇이) + 어떤 상황'의 조합으로 판단해 다른 말투에도 같은 조문이 나오게 한다.
COMBINATIONS = (
    (("연소", "미성년", "청소년", "고등학생", "중학생", "18세", "17세", "16세"),
     ("근로시간", "몇시간", "하루", "일할수", "초과근무"), LABOR, 69),
    (("임산부", "임신", "산모", "출산예정"),
     ("야간", "밤", "심야", "휴일근로", "휴일근무"), LABOR, 70),
    (("경영", "적자", "감원", "구조조정", "인원", "인력"),
     ("해고", "감축", "줄이", "정리"), LABOR, 24),
    (("부당", "구제", "노동위원회"),
     ("해고", "신청", "심판"), LABOR, 28),
    (("임금", "월급", "급여"),
     ("현금", "통장", "계좌", "이체", "지급방법"), LABOR, 43),
    (("유아", "아기", "모유", "수유", "육아", "생후"),
     ("시간", "보장", "청구", "먹이"), LABOR, 75),
    (("탄력", "변형", "집중근무", "선택근무"),
     ("근로시간", "근무", "도입", "제도"), LABOR, 51),
    (("산재", "요양", "업무상"),
     ("치료", "진료", "병원", "재활", "비용"), INJURY, 40),
    (("퇴직급여", "퇴직금", "퇴직연금"),
     ("제도", "설정", "의무", "규정"), RETIREMENT, 4),
    (("퇴직금", "퇴직급여", "퇴직연금"),
     ("30일", "평균임금", "지급"), RETIREMENT, 8),
    (("임금", "급여", "월급"),
     ("대장", "기록", "장부", "명세"), LABOR, 48),
    (("최저임금", "최저시급"),
     ("산입", "포함", "범위", "제외"), MINIMUM_WAGE, 6),
    (("사업장", "상시", "근로자수", "5인", "4인"),
     ("적용", "규모", "범위"), LABOR, 11),
)


# 구조 신호: 특정 문구를 별칭으로 외우지 않고, 서로 다른 낱말이 한 질문에 함께 있을 때만
# 성립하는 결합으로 조문을 찾는다. '일주일 + 몇 시간'은 주당 연장근로 한도, '계산 + 종이'는
# 임금명세서처럼, 같은 개념을 다른 말투로 물어도 걸린다.
STRUCTURAL_SIGNALS = (
    (r"(?=.*(?:일주일|한주|1주|주\s*에|주\s*\d+\s*시간))(?=.*(?:몇\s*시간|최대|한도|넘))",
     LABOR, "제53조"),
    (r"(?=.*(?:일주일|한주|1주))(?=.*(?:꽉|가득|빠짐없이|모두|개근|만근))"
     r"(?=.*(?:채|출근|일하|나가|근무))", LABOR, "제55조"),
    (r"(?=.*(?:오래\s*전|오래전|몇\s*년\s*전|수년\s*전|\d+\s*년\s*전))"
     r"(?=.*(?:임금|월급|급여|수당))(?=.*(?:청구|받을|지금|아직))", LABOR, "제49조"),
    (r"(?=.*(?:상사|동료|직장|회사))(?=.*(?:폭언|모욕|욕설|괴롭|따돌|왕따))"
     r"(?=.*(?:조사|대응|처리|막아|보호))", LABOR, "제76조의2"),
    (r"(?=.*(?:산재|업무상|다친|부상|재해))(?=.*(?:또|다시|추가|재수술|재요양|재발))"
     r"(?=.*(?:수술|치료|입원|요양))", INJURY, "제51조"),
    (r"(?=.*(?:계산|산정|내역|얼마))(?=.*(?:종이|서면|문서|적어|출력|명세))",
     LABOR, "제48조"),
    (r"(?=.*(?:그만[두둔둘뒀]|퇴사|사직|관두))"
     r"(?=.*(?:보름|14\s*일|십사일|2\s*주|한\s*달|30\s*일|지난|넘))"
     r"(?=.*(?:임금|월급|급여|돈|수당))", LABOR, "제36조"),
    # 해고를 서면이 아닌 문자·구두로 알렸는지 다툰다 → 서면 통지 원칙.
    (r"(?=.*(?:해고|해임|잘렸|잘랐))(?=.*(?:서면|문자|메일|카톡|구두|전화))"
     r"(?=.*(?:통보|통지|알려|알린|받))", LABOR, "제27조"),
    # 해고를 30일 전에 알리지 않아 그 기간 임금을 묻는다 → 해고예고.
    (r"(?=.*(?:해고|해임|잘렸|잘랐))(?=.*(?:30\s*일|한\s*달|삼십일))"
     r"(?=.*(?:임금|월급|급여|수당|예고|전에))", LABOR, "제26조"),
    # 산재로 일을 못 해 쉬는 동안의 소득·생활비를 묻는다 → 휴업급여.
    (r"(?=.*(?:산재|업무상|다쳐|부상|재해))(?=.*(?:쉬|요양|못\s*일|일을\s*못|치료|입원))"
     r"(?=.*(?:생활비|소득|돈|월급|보상|급여))", INJURY, "제52조"),
    # 회사 사정으로 일을 못 해 쉬는 동안의 임금을 묻는다 → 휴업수당.
    (r"(?=.*(?:휴업|회사\s*사정|일감|일을\s*못|일이\s*없|공장\s*가동))"
     r"(?=.*(?:월급|임금|급여|수당|돈))(?=.*(?:받|나오|지급|줘|주나))", LABOR, "제46조"),
    # 법이 정한 하루 근로시간 자체를 묻는다 → 1일 8시간 원칙.
    (r"(?=.*(?:법에서|법정|법상|법이\s*정한|법에\s*정한|법\s*기준))(?=.*(?:하루|1\s*일|일일))"
     r"(?=.*(?:몇\s*시간|최대|한도|정한))", LABOR, "제50조"),
)

# '저녁 10시'처럼 12시간제로 적은 시각은 22시로 바꿔 야간근로인지 본다.
_HOUR_WORDS = {hour: value for value, hour in enumerate(
    ("한", "두", "세", "네", "다섯", "여섯", "일곱", "여덟", "아홉", "열", "열한", "열두"), 1)}
_NIGHT_TIME = re.compile(r"(저녁|밤|야간|심야|새벽)\s*(\d{1,2}|한|두|세|네|다섯|여섯|일곱|여덟|아홉|열(?:\s*[한두])?)\s*시")


def _night_work(text: str) -> bool:
    for qualifier, hour in _NIGHT_TIME.findall(text):
        if hour.isdecimal():
            value = int(hour)
        else:
            if not (re.search(r"근무|근로|일했|일한|일하고|일을", text)
                    and re.search(r"지급|수당|가산", text)):
                continue
            value = _HOUR_WORDS[compact(hour)]
        if not 0 <= value <= 23:
            continue
        if qualifier != "새벽" and 1 <= value <= 11:
            value += 12
        elif value == 12 and qualifier in {"밤", "야간", "심야"}:
            value = 0
        if value >= 22 or value <= 6:
            return True
    return False


def structural_articles(question: str) -> list[tuple[str, str]]:
    """낱말 결합 구조로 찾은 조문 라벨. 별칭 매칭이 아니라 보조 근거로 쓴다."""
    text = unicodedata.normalize("NFKC", question).casefold()
    found = [(LABOR, "제56조")] if _night_work(text) else []
    for pattern, law, article in STRUCTURAL_SIGNALS:
        if (law, article) not in found and re.search(pattern, text, re.DOTALL):
            found.append((law, article))
    return found


# 조사·서술격 어미는 같은 표현의 변이로 본다 (예: '공휴일에 출근' ↔ '공휴일출근').
PARTICLES = "이|가|을|를|은|는|의|에|에서|에게|께|도|만|과|와|으로|로|라고|이라고"


def compact(value: str) -> str:
    return re.sub(r"[\s·・]", "", unicodedata.normalize("NFKC", value)).casefold()


def combination_articles(question: str) -> list[tuple[str, int]]:
    """질문에 두 개념군이 함께 나오면 그 조합에 해당하는 조문을 돌려준다."""
    normalized = compact(question)
    found: list[tuple[str, int]] = []
    for markers, context, law, article in COMBINATIONS:
        if (any(compact(marker) in normalized for marker in markers)
                and any(compact(word) in normalized for word in context)
                and (law, article) not in found):
            found.append((law, article))
    return found


def matched_topics(question: str, categories: list[str] | None = None) -> list[Topic]:
    normalized = compact(question)
    matches = []
    for topic in TOPICS:
        strengths = [len(compact(alias)) for alias in topic.aliases
                     if (re.search(r"(?<!추)가지급", normalized) if alias == "가지급"
                         else compact(alias) in normalized)]
        if strengths:
            matches.append((topic, max(strengths) + int(topic.category in (categories or []))))
    return [topic for topic, _ in sorted(matches, key=lambda match: -match[1])]


def search_phrases(question: str, topics: list[Topic]) -> list[str]:
    if topics:
        return list(dict.fromkeys(topic.legal for topic in topics))
    # 서비스에 검색어를 전달할 때 연락처·이메일·숫자 식별자는 제외한다.
    cleaned = re.sub(r"\S+@\S+|\d+(?:[-. ]\d+)*", " ", question)
    words = re.findall(r"[가-힣]{2,}", cleaned)
    return list(dict.fromkeys(words))[:4]


def linked_terms(api: LawAPI, phrases: list[str]) -> list[dict[str, str]]:
    links = []
    for phrase in phrases[:2]:
        root = api.optional("dlytrmRlt", detail=True, query=phrase)
        everyday = next((node.text.strip() for node in root.iter("일상용어명") if node.text), phrase)
        for row in rows(root, "법령용어명"):
            legal = field(row, "법령용어명")
            relation = field(row, "용어관계코드")
            if legal and relation != "140302":
                link = {"everyday": everyday, "legal": legal, "source": "law_go_kr"}
                if link not in links:
                    links.append(link)
            if len(links) >= 6:
                return links
    return links
