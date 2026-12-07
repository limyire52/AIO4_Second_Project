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
LABOR_LAWS = (LABOR, LABOR_DECREE, MINIMUM_WAGE, MINIMUM_WAGE_DECREE, RETIREMENT, INJURY, INJURY_DECREE)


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
          ("급여명세서", "월급명세서", "임금명세서", "급여내역서")),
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
    Topic("근로계약", "회사에서 괴롭힘", "직장 내 괴롭힘", LABOR, (76,),
          ("직장내괴롭힘", "직장갑질", "상사가괴롭", "상사의폭언", "회사에서괴롭")),
    Topic("퇴직·해고", "갑자기 잘림", "해고", LABOR, (23, 26, 27, 28),
          ("해고", "잘렸", "잘랐", "나오지말", "그만나오", "짤렸", "회사에서잘")),
    Topic("퇴직·해고", "갑자기 잘렸을 때 받는 수당", "해고예고수당", LABOR, (26,),
          ("해고예고", "오늘부로나오지말")),
    Topic("퇴직·해고", "퇴직금", "퇴직금", RETIREMENT, (8, 9, 4),
          ("퇴직금", "퇴직연금", "퇴직급여")),
    Topic("산재·사고", "일하다 다침", "업무상 재해", INJURY, (37, 40, 52),
          ("일하다다", "일하다가다", "근무중다", "작업중다", "산재", "업무상재해", "출퇴근사고")),
)

# 같은 조 번호의 가지 조문은 법령 XML의 조번호·가지번호와 따로 비교한다.
BRANCHED_ARTICLES = {"직장 내 괴롭힘": ((76, 2), (76, 3))}


def topic_articles(topic: Topic) -> tuple[tuple[int, int], ...]:
    return BRANCHED_ARTICLES.get(topic.legal) or tuple((number, 0) for number in topic.articles)


def compact(value: str) -> str:
    return re.sub(r"[\s·・]", "", unicodedata.normalize("NFKC", value)).casefold()


def matched_topics(question: str, categories: list[str] | None = None) -> list[Topic]:
    normalized = compact(question)
    matches = []
    for topic in TOPICS:
        strengths = [len(compact(alias)) for alias in topic.aliases if compact(alias) in normalized]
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
