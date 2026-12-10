"""팀 Tool 계약, XML 파싱 및 예외 처리의 네트워크 없는 검증."""
from __future__ import annotations

import contextlib
import importlib
import io
import json
import os
import unittest
from datetime import date
from unittest.mock import patch
from urllib.error import URLError
from urllib.parse import parse_qs, urlsplit

drf = importlib.import_module("2_data_search.law_api")
terms = importlib.import_module("2_data_search.labor_terms")
search = importlib.import_module("2_data_search.search")
fetch = importlib.import_module("2_data_search.fetch")
analytics = importlib.import_module("2_data_search.calculation_requirements")

LAW_LIST = """
<LawSearch><totalCnt>2</totalCnt><resultCode>00</resultCode><resultMsg>success</resultMsg>
<law><법령일련번호>45</법령일련번호><법령명한글>근로기준법</법령명한글>
<시행일자>20270101</시행일자><공포일자>20251120</공포일자><공포번호>20123</공포번호></law>
<law><법령일련번호>44</법령일련번호><법령명한글>근로기준법</법령명한글>
<시행일자>20251101</시행일자><공포일자>20250501</공포일자><공포번호>20010</공포번호></law>
</LawSearch>
"""
LAW_BODY = """
<법령><기본정보><시행일자>20251101</시행일자></기본정보><조문>
<조문단위><조문번호>0056</조문번호><조문가지번호>00</조문가지번호>
<조문제목>연장·야간 및 휴일 근로</조문제목><조문여부>조문</조문여부>
<조문시행일자>20251001</조문시행일자><조문내용>시험용 제56조 문구.</조문내용>
<항><항번호>①</항번호><항내용>시험용 제1항.</항내용>
<호><호내용>시험용 제1호.</호내용><목><목내용>시험용 가목.</목내용></목></호></항>
<항><항번호>②</항번호><항내용>시험용 제2항.</항내용></항></조문단위>
<조문단위><조문번호>0076</조문번호><조문가지번호>02</조문가지번호>
<조문제목>직장 내 괴롭힘</조문제목><조문여부>Y</조문여부>
<조문내용>시험용 제76조의2.</조문내용></조문단위>
<조문단위><조문번호>0053</조문번호><조문여부>Y</조문여부>
<조문시행일자>20270101</조문시행일자><조문내용>시행 전 시험용 문구.</조문내용></조문단위>
</조문></법령>
"""


RANK_LAW_LIST = """
<LawSearch><totalCnt>3</totalCnt><resultCode>00</resultCode><resultMsg>success</resultMsg>
<law><법령일련번호>44</법령일련번호><법령명한글>근로기준법</법령명한글>
<시행일자>20251101</시행일자><공포일자>20250501</공포일자><공포번호>20010</공포번호></law>
<law><법령일련번호>88</법령일련번호><법령명한글>최저임금법</법령명한글>
<시행일자>20251101</시행일자><공포일자>20250501</공포일자><공포번호>20011</공포번호></law>
<law><법령일련번호>99</법령일련번호><법령명한글>산업재해보상보험법</법령명한글>
<시행일자>20251101</시행일자><공포일자>20250501</공포일자><공포번호>20012</공포번호></law>
<law><법령일련번호>55</법령일련번호><법령명한글>근로자퇴직급여 보장법</법령명한글>
<시행일자>20251101</시행일자><공포일자>20250501</공포일자><공포번호>20013</공포번호></law>
<law><법령일련번호>77</법령일련번호><법령명한글>기간제 및 단시간근로자 보호 등에 관한 법률</법령명한글>
<시행일자>20251101</시행일자><공포일자>20250501</공포일자><공포번호>20014</공포번호></law>
</LawSearch>
"""
RANK_FIXED_BODY = """<법령><기본정보><시행일자>20251101</시행일자></기본정보><조문>
<조문단위><조문번호>0004</조문번호><조문가지번호>00</조문가지번호>
<조문제목>기간제근로자의 사용</조문제목><조문여부>Y</조문여부><조문내용>시험용 기간제법 제4조.</조문내용></조문단위>
<조문단위><조문번호>0005</조문번호><조문가지번호>00</조문가지번호>
<조문제목>기간의 정함이 없는 근로자로의 전환</조문제목><조문여부>Y</조문여부>
<조문내용>시험용 기간제법 제5조.</조문내용></조문단위>
<조문단위><조문번호>0006</조문번호><조문가지번호>00</조문가지번호>
<조문제목>단시간근로자의 초과근로 제한</조문제목><조문여부>Y</조문여부>
<조문내용>시험용 기간제법 제6조.</조문내용></조문단위>
<조문단위><조문번호>0008</조문번호><조문가지번호>00</조문가지번호>
<조문제목>차별적 처우의 금지</조문제목><조문여부>Y</조문여부>
<조문내용>시험용 기간제법 제8조.</조문내용></조문단위>
</조문></법령>
"""
RANK_LABOR_BODY = """
<법령><기본정보><시행일자>20251101</시행일자></기본정보><조문>
<조문단위><조문번호>0023</조문번호><조문가지번호>00</조문가지번호>
<조문제목>해고 등의 제한</조문제목><조문여부>Y</조문여부><조문내용>시험용 제23조.</조문내용></조문단위>
<조문단위><조문번호>0026</조문번호><조문가지번호>00</조문가지번호>
<조문제목>해고의 예고</조문제목><조문여부>Y</조문여부><조문내용>시험용 제26조.</조문내용></조문단위>
<조문단위><조문번호>0027</조문번호><조문가지번호>00</조문가지번호>
<조문제목>해고의 서면 통지</조문제목><조문여부>Y</조문여부><조문내용>시험용 제27조.</조문내용></조문단위>
<조문단위><조문번호>0055</조문번호><조문가지번호>00</조문가지번호>
<조문제목>휴일</조문제목><조문여부>Y</조문여부><조문내용>시험용 제55조.</조문내용></조문단위>
<조문단위><조문번호>0056</조문번호><조문가지번호>00</조문가지번호>
<조문제목>연장·야간 및 휴일 근로</조문제목><조문여부>Y</조문여부><조문내용>시험용 제56조.</조문내용></조문단위>
<조문단위><조문번호>0060</조문번호><조문가지번호>00</조문가지번호>
<조문제목>연차 유급휴가</조문제목><조문여부>Y</조문여부><조문내용>시험용 제60조.</조문내용></조문단위>
<조문단위><조문번호>0061</조문번호><조문가지번호>00</조문가지번호>
<조문제목>연차 유급휴가의 사용 촉진</조문제목><조문여부>Y</조문여부><조문내용>시험용 제61조.</조문내용></조문단위>
<조문단위><조문번호>0076</조문번호><조문가지번호>02</조문가지번호>
<조문제목>직장 내 괴롭힘의 금지</조문제목><조문여부>Y</조문여부><조문내용>시험용 제76조의2.</조문내용></조문단위>
<조문단위><조문번호>0076</조문번호><조문가지번호>03</조문가지번호>
<조문제목>직장 내 괴롭힘 발생 시 조치</조문제목><조문여부>Y</조문여부><조문내용>시험용 제76조의3.</조문내용></조문단위>
<조문단위><조문번호>0078</조문번호><조문가지번호>00</조문가지번호>
<조문제목>보상 청구권</조문제목><조문여부>Y</조문여부><조문내용>시험용 제78조.</조문내용></조문단위>
<조문단위><조문번호>0079</조문번호><조문가지번호>00</조문가지번호>
<조문제목>심사와 중재</조문제목><조문여부>Y</조문여부><조문내용>시험용 제79조.</조문내용></조문단위>
<조문단위><조문번호>0008</조문번호><조문가지번호>00</조문가지번호>
<조문제목>폭행의 금지</조문제목><조문여부>Y</조문여부><조문내용>시험용 제8조.</조문내용></조문단위>
<조문단위><조문번호>0043</조문번호><조문가지번호>00</조문가지번호>
<조문제목>임금 지급</조문제목><조문여부>Y</조문여부><조문내용>시험용 제43조.</조문내용></조문단위>
<조문단위><조문번호>0049</조문번호><조문가지번호>00</조문가지번호>
<조문제목>임금의 시효</조문제목><조문여부>Y</조문여부><조문내용>시험용 제49조.</조문내용></조문단위>
<조문단위><조문번호>0063</조문번호><조문가지번호>00</조문가지번호>
<조문제목>적용의 제외</조문제목><조문여부>Y</조문여부><조문내용>시험용 제63조.</조문내용></조문단위>
<조문단위><조문번호>0009</조문번호><조문가지번호>00</조문가지번호>
<조문제목>중간착취의 배제</조문제목><조문여부>Y</조문여부><조문내용>시험용 제9조.</조문내용></조문단위>
<조문단위><조문번호>0021</조문번호><조문가지번호>00</조문가지번호>
<조문제목>전차금 상계의 금지</조문제목><조문여부>Y</조문여부><조문내용>시험용 제21조.</조문내용></조문단위>
<조문단위><조문번호>0042</조문번호><조문가지번호>00</조문가지번호>
<조문제목>계약 서류의 보존</조문제목><조문여부>Y</조문여부><조문내용>시험용 제42조.</조문내용></조문단위>
<조문단위><조문번호>0074</조문번호><조문가지번호>02</조문가지번호>
<조문제목>태아검진 시간의 허용 등</조문제목><조문여부>Y</조문여부><조문내용>시험용 제74조의2.</조문내용></조문단위>
</조문></법령>
"""
RANK_SEVERANCE_BODY = """
<법령><기본정보><시행일자>20251101</시행일자></기본정보><조문>
<조문단위><조문번호>0004</조문번호><조문가지번호>00</조문가지번호>
<조문제목>퇴직급여제도의 설정</조문제목><조문여부>Y</조문여부><조문내용>시험용 퇴직급여법 제4조.</조문내용></조문단위>
<조문단위><조문번호>0008</조문번호><조문가지번호>00</조문가지번호>
<조문제목>퇴직금제도의 설정</조문제목><조문여부>Y</조문여부><조문내용>시험용 퇴직급여법 제8조.</조문내용></조문단위>
<조문단위><조문번호>0009</조문번호><조문가지번호>00</조문가지번호>
<조문제목>퇴직금의 지급</조문제목><조문여부>Y</조문여부><조문내용>시험용 퇴직급여법 제9조.</조문내용></조문단위>
</조문></법령>
"""
RANK_MINWAGE_BODY = """
<법령><기본정보><시행일자>20251101</시행일자></기본정보><조문>
<조문단위><조문번호>0005</조문번호><조문가지번호>00</조문가지번호>
<조문제목>수습 중인 근로자에 대한 최저임금</조문제목><조문여부>Y</조문여부>
<조문내용>시험용 최저임금법 제5조.</조문내용></조문단위>
<조문단위><조문번호>0005</조문번호><조문가지번호>02</조문가지번호>
<조문제목>최저임금의 적용 제외</조문제목><조문여부>Y</조문여부>
<조문내용>시험용 최저임금법 제5조의2.</조문내용></조문단위>
<조문단위><조문번호>0006</조문번호><조문가지번호>00</조문가지번호>
<조문제목>최저임금의 효력</조문제목><조문여부>Y</조문여부>
<조문내용>시험용 최저임금법 제6조.</조문내용></조문단위>
</조문></법령>
"""
RANK_INJURY_BODY = """
<법령><기본정보><시행일자>20251101</시행일자></기본정보><조문>
<조문단위><조문번호>0037</조문번호><조문가지번호>00</조문가지번호>
<조문제목>업무상의 재해의 인정 기준</조문제목><조문여부>Y</조문여부>
<조문내용>시험용 산재보험법 제37조.</조문내용></조문단위>
<조문단위><조문번호>0040</조문번호><조문가지번호>00</조문가지번호>
<조문제목>업무상의 재해의 인정 기준</조문제목><조문여부>Y</조문여부>
<조문내용>시험용 산재보험법 제40조.</조문내용></조문단위>
<조문단위><조문번호>0041</조문번호><조문가지번호>00</조문가지번호>
<조문제목>업무상의 재해의 인정 기준</조문제목><조문여부>Y</조문여부>
<조문내용>시험용 산재보험법 제41조.</조문내용></조문단위>
<조문단위><조문번호>0051</조문번호><조문가지번호>00</조문가지번호>
<조문제목>재요양</조문제목><조문여부>Y</조문여부><조문내용>시험용 산재보험법 제51조.</조문내용></조문단위>
</조문></법령>
"""


class FakeHTTPResponse:
    def __init__(self, xml):
        self.xml = xml

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def read(self, _size):
        return self.xml.encode("utf-8")


class DataSearchTests(unittest.TestCase):
    def setUp(self):
        key = patch.dict(os.environ, {"LAW_API_OC": "fixture-secret"})
        key.start()
        self.addCleanup(key.stop)
        opener = patch.object(drf, "build_opener")
        self.open = opener.start().return_value.open
        self.addCleanup(opener.stop)
        # 응답 캐시가 테스트 사이에 남으면 요청 횟수 검증이 흔들린다.
        drf.clear_cache()
        self.requests = []
        self.open.side_effect = self._request
        self.documents = {
            ("eflaw", False): LAW_LIST,
            ("eflaw", True): LAW_BODY,
            ("dlytrmRlt", True): """<Rlt><검색결과개수>1</검색결과개수><일상용어명>야근비</일상용어명>
                <entry><법령용어명>연장근로</법령용어명><용어관계코드>140301</용어관계코드></entry>
                <entry><법령용어명>정상근로</법령용어명><용어관계코드>140302</용어관계코드></entry></Rlt>""",
            ("lstrmRltJo", True): "<Rlt><검색결과개수>0</검색결과개수></Rlt>",
            ("aiSearch", False): "<AiSearch><검색결과개수>0</검색결과개수></AiSearch>",
            ("prec", False): """<PrecSearch><totalCnt>1</totalCnt><prec>
                <판례일련번호>123</판례일련번호><사건번호>2025다123</사건번호><사건명>시험 판례</사건명>
                <법원명>대법원</법원명><판례상세링크>https://www.law.go.kr/?OC=fixture-secret</판례상세링크>
                </prec></PrecSearch>""",
            ("prec", True): """<PrecService><판결요지>공식 요지 XML 예시</판결요지>
                <참조조문>「근로기준법」 제56조</참조조문></PrecService>""",
            ("moelCgmExpc", False): """<CgmExpc><resultCode>00</resultCode><resultMsg>success</resultMsg>
                <row><법령해석일련번호>321</법령해석일련번호>
                <안건번호>시험-12</안건번호><안건명>시험 해석</안건명></row></CgmExpc>""",
            ("moelCgmExpc", True): "<CgmExpc><회답>공식 회답 XML 예시</회답></CgmExpc>",
        }

    def _request(self, request, **_):
        url = urlsplit(request.full_url)
        params = {key: value[0] for key, value in parse_qs(url.query).items()}
        self.requests.append(params)
        self.assertEqual(url.hostname, "www.law.go.kr")
        self.assertEqual(params["OC"], "fixture-secret")
        document = self.documents[params["target"], "lawService" in url.path]
        if isinstance(document, dict):
            document = document[params["MST"]]
        return FakeHTTPResponse(document)

    def test_workplace_question_returns_verified_effective_article(self):
        result = search.search_law_articles("야근비를 안 줬어요", "2025-12-01", limit=1)
        self.assertEqual(result["status"], "success")
        source, = result["sources"]
        self.assertEqual(source["article"], "제56조")
        self.assertEqual(source["effective_date"], "2025-10-01")
        self.assertEqual(source["verified"], "verified")
        self.assertIn("(20251101,20010,20250501)", source["url"])
        self.assertEqual({item["source"] for item in result["data"]["term_mappings"]}, {"workplace", "law_go_kr"})
        self.assertIn(("44", "20251101"), [(row.get("MST"), row.get("efYd")) for row in self.requests])
        self.assertNotIn("fixture-secret", repr(result))

    def test_direct_article_and_paragraph(self):
        with patch.object(drf, "today_in_korea", return_value=date(2025, 12, 1)):
            result = fetch.fetch_law_article("근로기준법", "제56조 제1항")
        self.assertEqual(result["data"]["text"], "시험용 제1항.\n시험용 제1호.\n시험용 가목.")
        self.assertEqual(result["sources"][0]["article"], "제56조 제1항")
        self.assertEqual(self.requests[-1]["JO"], "005600")

    def test_search_exposes_contract_calculation_requirements(self):
        result = search.search_law_articles("표준근로계약서 확인", "2025-12-01")
        plan = result["data"]["analytics_plan"]
        self.assertEqual(plan["reference_date"], "2025-12-01")
        self.assertEqual(plan["standard_contract"]["article"], "제17조")
        self.assertEqual([item["calc_type"] for item in plan["calculations"]],
                         ["minwage", "overtime", "annual", "weekly_holiday"])
        self.assertIn("ordinary_hourly_wage", plan["calculations"][1]["required_inputs"])
        self.assertIn("unused_payable_leave_days", plan["calculations"][2]["required_inputs"])
        direct = search.search_law_articles("근로기준법 제56조", "2025-12-01")
        self.assertEqual([item["calc_type"] for item in direct["data"]["analytics_plan"]["calculations"]], ["overtime"])

    def test_expanded_calculation_intents_have_distinct_pending_handoffs(self):
        cases = {
            "주휴수당을 못 받았어요": ("weekly_holiday", "제55조"),
            "오늘부로 나오지 말래요": ("dismissal_notice", "제26조"),
            "회사 사정으로 쉬었는데 임금을 일부 받았어요": ("shutdown_allowance", "제46조"),
            "밀린 월급 이자": ("wage_delay_interest", "제37조"),
            "평균임금을 어떻게 계산하나요": ("average_wage", "제2조"),
            "퇴직금 얼마인지 봐주세요": ("severance", "제8조"),
        }
        for issue, (kind, article) in cases.items():
            with self.subTest(issue=issue):
                result = search.search_law_articles(issue, "2025-12-01")
                item, = result["data"]["analytics_plan"]["calculations"]
                self.assertEqual(item["calc_type"], kind)
                self.assertEqual(item["m3_status"], "pending")
                self.assertEqual(item["law_targets"][0]["article"], article)

    def test_shutdown_allowance_and_injury_are_distinct(self):
        plan = analytics.plan_calculations("산재 휴업급여가 궁금해요", "2025-12-01")
        self.assertEqual([row["calc_type"] for row in plan["calculations"]], ["injury"])
        result = search.search_law_articles("근로기준법 시행령 제26조", "2025-12-01")
        item, = result["data"]["analytics_plan"]["calculations"]
        self.assertEqual(item["calc_type"], "shutdown_allowance")

    def test_workplace_retrieval_joins_slant_terms_and_live_law(self):
        result = search.search_law_articles("공짜 야근에 야근비를 못 받았어요", "2025-12-01")
        context = result["data"]["retrieval_context"]
        match = next(row for row in context["matches"] if row["source_id"] == "unpaid-overtime")
        self.assertIn("공짜야근", match["expressions"])
        self.assertIn("야간근로", match["search_terms"])
        self.assertTrue(match["clarifications"])
        self.assertEqual(result["sources"][0]["article"], "제56조")
        self.assertIn("https://labor.moel.go.kr/reportCntr/inclusiveWage.do",
                      {item["url"] for item in context["evidence"]})

    def test_expense_only_returns_company_policy_checklist_without_law_queries(self):
        result = search.search_law_articles("일비를 아직 못 받았어요", "2025-12-01")
        self.assertEqual(result["status"], "empty")
        item, = result["data"]["analytics_plan"]["calculations"]
        self.assertEqual(item["calc_type"], "travel_expense")
        self.assertEqual(result["data"]["retrieval_context"]["evidence"][0]["source_type"], "public_sector_example")
        self.assertFalse(self.requests)

    def test_shared_labor_slang_context_reaches_the_operating_search(self):
        retrieval = importlib.import_module("2_data_search.workplace_retrieval")
        scenarios = {
            "매장이 한산하면 꺾기를 시켜요": ("employer-shutdown", "제46조"),
            "빨간날 출근 후 대휴를 줬어요": ("holiday-compensation", "제57조"),
            "반반차는 어떻게 차감해요?": ("annual-leave-units", "제60조"),
            "연차 촉진 메일을 받았어요": ("annual-leave-promotion", "제61조"),
            "회사에서 권고사직 종용을 해요": ("contested-resignation", "제23조"),
            "수습 깎기 때문에 시급이 줄었어요": ("probation-minimum-wage", "제5조"),
            "3.3% 떼는데 출근시간을 정해요": ("worker-classification", "제2조"),
            "인턴에게 열정페이를 요구해요": ("unpaid-training", "제43조"),
            "병원에서 태움을 당했어요": ("workplace-bullying", "제76조의2"),
        }
        for question, (source_id, article) in scenarios.items():
            with self.subTest(question=question):
                mapped = retrieval.retrieve_workplace_context(question, "2025-12-01")
                response = search.search_law_articles(question, "2025-12-01")
                self.assertEqual(response["data"]["retrieval_context"], mapped)
                match = next(row for row in mapped["matches"] if row["source_id"] == source_id)
                self.assertIn(article, {target["article"] for target in match["law_targets"]})
                self.assertTrue(match["clarifications"])
        self.assertFalse(retrieval.retrieve_workplace_context("팔꺾기 동작")["matches"])
        night = retrieval.retrieve_workplace_context("야간꺾기를 당했어요")["matches"]
        self.assertTrue({"employer-shutdown", "unpaid-overtime"} <= {row["source_id"] for row in night})

    def test_shortened_shift_has_a_pending_shutdown_calculation(self):
        result = search.search_law_articles("매장 손님이 없으면 꺾기를 시켜요", "2025-12-01")
        plan = result["data"]["analytics_plan"]["calculations"]
        self.assertIn(("shutdown_allowance", "pending"), {(row["calc_type"], row["m3_status"]) for row in plan})

    def test_retrieval_filters_future_precedent_and_transition(self):
        retrieval = importlib.import_module("2_data_search.workplace_retrieval")
        old = retrieval.retrieve_workplace_context("정기상여금과 지연이자", "2024-12-18")
        self.assertEqual(old["evidence"], [])
        current = retrieval.retrieve_workplace_context("정기상여금과 지연이자", "2025-12-01")
        self.assertEqual({item["source_type"] for item in current["evidence"]},
                         {"supreme_court_precedent", "transitional_rule"})

    def _confirmed_overtime(self):
        reference_date = "2025-12-01"
        law_result = search.search_law_articles("근로기준법 제56조", reference_date)
        confirmed = {
            "overtime_hours": 10,
            "employee_count": 5,
            "ordinary_monthly_basis_hours": 209,
            "applicability_confirmed": True,
            "ordinary_wage_confirmed": True,
            "base_salary_is_monthly_ordinary_wage": True,
            "article_56_applies": True,
            "daytime_overtime_only": True,
        }
        return confirmed, {"reference_date": reference_date, "law_result": law_result}

    def test_overtime_handoff_requires_confirmed_assumptions(self):
        inputs, law = self._confirmed_overtime()
        inputs["base_salary"] = 2_090_000
        handoff = analytics.prepare_overtime_inputs(inputs, **law)
        self.assertEqual(handoff["m3_kwargs"], {"calc_type": "overtime", "inputs": {
            **{key: value for key, value in inputs.items() if key != "employee_count"}, **law,
        }})
        inputs["ordinary_monthly_basis_hours"] = 174
        compatible = analytics.prepare_overtime_inputs(inputs, **law)
        self.assertEqual(compatible["m3_kwargs"]["inputs"]["ordinary_monthly_basis_hours"], 174)
        inputs.update(ordinary_monthly_basis_hours=0, article_56_applies=None)
        handoff = analytics.prepare_overtime_inputs(inputs, **law)
        self.assertIsNone(handoff["m3_kwargs"])
        self.assertEqual(handoff["missing_inputs"], ["article_56_applies"])
        self.assertEqual(handoff["unsupported_inputs"], ["ordinary_monthly_basis_hours"])

    def test_overtime_handoff_requires_matching_verified_law_result(self):
        confirmed, law = self._confirmed_overtime()
        confirmed["base_salary"] = 2_090_000
        absent = analytics.prepare_overtime_inputs(confirmed)
        self.assertIsNone(absent["m3_kwargs"])
        self.assertEqual(absent["missing_inputs"], ["reference_date", "law_result"])
        verified = law["law_result"]
        source, = verified["sources"]
        for invalid in (
            {**verified, "data": {**verified["data"], "reference_date": "2024-12-01"}},
            {**verified, "sources": [{**source, "verified": "unverified"}]},
            {**verified, "sources": [{**source, "effective_date": "2026-01-01"}]},
            {**verified, "sources": [{**source, "url": "https://law.go.kr.example"}]},
            {**verified, "sources": []},
        ):
            with self.subTest(law_result=invalid):
                blocked = analytics.prepare_overtime_inputs(
                    confirmed, reference_date=law["reference_date"], law_result=invalid,
                )
                self.assertIsNone(blocked["m3_kwargs"])
                self.assertEqual(blocked["unsupported_inputs"], ["law_result"])

    def test_overtime_uses_confirmed_m3_base_salary_alias(self):
        confirmed, law = self._confirmed_overtime()
        fact = {
            "field": "base_salary", "value": "2090000", "unit": "원",
            "raw_text": "본봉 2,090,000원", "page": 1, "needs_review": True,
        }
        extract = {"status": "success", "data": {"facts": [fact]}}

        pending = analytics.prepare_overtime_inputs(confirmed, m3_result=extract, **law)
        self.assertIsNone(pending["m3_kwargs"])
        self.assertEqual(pending["missing_inputs"], ["base_salary"])

        handoff = analytics.prepare_overtime_inputs(
            confirmed, m3_result=extract, monthly_base_salary_confirmed=True, **law,
        )
        self.assertEqual(handoff, {
            "m3_kwargs": {"calc_type": "overtime", "inputs": {
                "base_salary": 2_090_000,
                **{key: value for key, value in confirmed.items() if key != "employee_count"}, **law,
            }},
            "missing_inputs": [], "unsupported_inputs": [],
        })
        calculate = importlib.import_module("3_analytics.calc").calculate_labor
        result = calculate(**handoff["m3_kwargs"])
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["data"]["expected_amount"], 150_000)
        self.assertNotIn("base_salary", confirmed)
        self.assertTrue(fact["needs_review"])

        extract["data"]["facts"].append({**fact, "value": 2_300_000})
        ambiguous = analytics.prepare_overtime_inputs(
            confirmed, m3_result=extract, monthly_base_salary_confirmed=True, **law,
        )
        self.assertIsNone(ambiguous["m3_kwargs"])
        self.assertEqual(ambiguous["missing_inputs"], ["base_salary"])

    def test_overtime_handoff_requires_same_scope_confirmation_for_actual_paid(self):
        confirmed, law = self._confirmed_overtime()
        confirmed.update(base_salary=2_090_000, actual_paid=121_500)
        pending = analytics.prepare_overtime_inputs(confirmed, **law)
        self.assertIsNone(pending["m3_kwargs"])
        self.assertEqual(pending["missing_inputs"], ["actual_paid_same_scope_confirmed"])
        confirmed["actual_paid_same_scope_confirmed"] = True
        handoff = analytics.prepare_overtime_inputs(confirmed, **law)
        self.assertEqual(handoff["m3_kwargs"]["inputs"]["actual_paid"], 121_500)
        self.assertIs(handoff["m3_kwargs"]["inputs"]["actual_paid_same_scope_confirmed"], True)

    def test_overtime_needs_hours_and_work_type_when_only_special_duty_pay_is_extracted(self):
        extract = {"status": "success", "data": {"facts": [{
            "field": "holiday_pay", "value": "150000", "unit": "원",
            "raw_text": "특근대 150,000원", "page": 1, "needs_review": True,
        }]}}
        handoff = analytics.prepare_overtime_inputs(
            {}, m3_result=extract, monthly_base_salary_confirmed=True,
        )
        self.assertIsNone(handoff["m3_kwargs"])
        self.assertEqual(handoff["missing_inputs"], [
            "base_salary", "overtime_hours", "employee_count", "ordinary_monthly_basis_hours",
            "applicability_confirmed", "ordinary_wage_confirmed", "base_salary_is_monthly_ordinary_wage",
            "article_56_applies", "daytime_overtime_only", "reference_date", "law_result",
        ])
        self.assertEqual(handoff["unsupported_inputs"], [])

    def test_explicit_branch_and_future_filter(self):
        request = "근로기준법 제76조의2 및 제53조"
        result = search.search_law_articles(request, "2025-12-01")
        self.assertEqual([item["article"] for item in result["sources"]], ["제76조의2"])
        self.assertEqual([call["target"] for call in self.requests], ["eflaw", "eflaw"])

    def test_p4_search_accepts_law_name_without_article_number(self):
        result = search.search_law_articles("근로 기준법", "2025-12-01", limit=1)
        self.assertEqual(result["status"], "success")
        article, = result["data"]["articles"]
        self.assertEqual(article["article"], "제56조")
        self.assertEqual(article["title"], "연장·야간 및 휴일 근로")
        self.assertEqual([call["target"] for call in self.requests], ["eflaw", "eflaw"])

    def test_law_and_case_tools_handle_the_same_korean_query(self):
        query = "근로기준법 제56조"
        self.documents["moelCgmExpc", True] = "<CgmExpc><관련법령>근로기준법 제56조</관련법령></CgmExpc>"
        law = search.search_law_articles(query, "2025-12-01")
        self.assertEqual(law["status"], "success")
        self.assertEqual(law["data"]["articles"][0]["article"], "제56조")
        cases = fetch.search_precedents(query, limit=1)
        self.assertEqual(cases["status"], "success")
        self.assertEqual(len(cases["data"]["precedents"]), 1)
        self.assertEqual(len(cases["data"]["administrative_cases"]), 1)

    def test_no_result_and_no_request_for_missing_input(self):
        self.assertEqual(search.search_law_articles("", "2025-12-01")["missing_inputs"], ["issue"])
        self.assertEqual(search.search_law_articles("야근", "2025-02-30")["status"], "error")
        self.assertFalse(self.requests)
        self.assertEqual(search.search_law_articles("근로기준법 제56조", "2020-01-01")["status"], "empty")

    def test_authentication_error_is_not_empty(self):
        self.documents["eflaw", False] = "<Response><result>인증 실패</result></Response>"
        result = search.search_law_articles("근로기준법 제56조", "2025-12-01")
        self.assertEqual(result["status"], "error")
        self.assertIn("OC", result["error"])

    def test_network_exception_does_not_expose_oc(self):
        self.open.side_effect = URLError("https://www.law.go.kr/?OC=fixture-secret")
        result = search.search_law_articles("근로기준법 제56조", "2025-12-01")
        self.assertEqual(result["status"], "error")
        self.assertNotIn("fixture-secret", repr(result))

    def test_optional_term_error_keeps_official_statute(self):
        self.documents["dlytrmRlt", True] = "<Response><result>인증 실패</result></Response>"
        result = search.search_law_articles("야근비", "2025-12-01")
        self.assertEqual(result["status"], "success")
        self.assertTrue(result["data"]["warnings"])
        self.assertEqual(result["sources"][0]["article"], "제56조")

    def test_precedents_and_administrative_cases_follow_the_issue(self):
        result = fetch.search_precedents("야근비를 못 받았어요", limit=1)
        self.assertEqual(result["status"], "success")
        precedent, = result["data"]["precedents"]
        interpretation, = result["data"]["administrative_cases"]
        self.assertEqual(precedent["summary"], "공식 요지 XML 예시")
        self.assertEqual(precedent["related_articles"][0]["match"], "citation")
        self.assertEqual(interpretation["summary"], "공식 회답 XML 예시")
        self.assertTrue(all(item["match"] == "topic" for item in interpretation["related_articles"]))
        self.assertNotIn("fixture-secret", repr(result))
        self.assertIn(("연장근로", "400201"),
                      [(row.get("query"), row.get("org")) for row in self.requests])

    def test_article_case_search_skips_unrelated_decision_and_empty_term_is_not_error(self):
        self.documents["prec", True] = "<PrecService><참조조문>민법 제56조</참조조문></PrecService>"
        self.documents["moelCgmExpc", False] = "<CgmExpc><totalCnt>0</totalCnt></CgmExpc>"
        result = fetch.search_precedents("근로기준법 제56조", limit=1)
        self.assertEqual(result["status"], "empty")
        self.assertIn('"근로기준법 제56조"', [request.get("query") for request in self.requests])
        self.documents["dlytrmRlt", True] = "<Law>일치하는 일상용어가 없습니다. 검색조건을 확인하여 주십시오.</Law>"
        self.assertEqual(drf.LawAPI().get("dlytrmRlt", detail=True, query="야근비").tag, "empty")

    def test_precedent_exact_case_number_and_invalid_detail(self):
        self.documents["prec", True] = "<Response><result>인증 실패</result></Response>"
        result = fetch.search_precedents("대법원 2025다123 판례")
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["data"]["precedents"][0]["summary_source"], "official_title")
        self.assertTrue(result["data"]["warnings"])
        self.assertEqual(self.requests[0]["nb"], "2025다123")
        self.assertEqual(result["data"]["administrative_cases"], [])

    def test_precedent_no_results_is_empty(self):
        self.documents["prec", False] = "<PrecSearch><totalCnt>0</totalCnt></PrecSearch>"
        self.documents["moelCgmExpc", False] = "<CgmExpc><totalCnt>0</totalCnt></CgmExpc>"
        result = fetch.search_precedents("연장근로", limit=1)
        self.assertEqual(result["status"], "empty")
        self.assertEqual(result["sources"], [])

    def test_administrative_case_without_number_retains_title_link(self):
        self.documents["moelCgmExpc", False] = """<CgmExpc><cgmExpc>
            <법령해석일련번호>321</법령해석일련번호><안건명>시험 해석</안건명>
            </cgmExpc></CgmExpc>"""
        result = fetch.search_precedents("연장근로", limit=1)
        item, = result["data"]["administrative_cases"]
        self.assertEqual(item["case_no"], "")
        self.assertEqual(item["title"], "시험 해석")
        self.assertIn("/중앙부처1차해석/", item["url"])

    def test_official_semantic_candidate_is_resolved_against_current_xml(self):
        self.documents["aiSearch", False] = """<AiSearch><row><법령명>근로기준법</법령명>
            <조문번호>007602</조문번호><조문내용>검색 색인의 옛 문구</조문내용></row></AiSearch>"""
        result = search.search_law_articles("상사의 반복적인 모욕", "2025-12-01")
        self.assertEqual(result["data"]["articles"][0]["text"], "시험용 제76조의2.")

    def test_weak_search_finds_verified_article_outside_official_candidates(self):
        self.documents["aiSearch", False] = """<AiSearch><row><법령명>근로기준법</법령명>
            <조문번호>007602</조문번호></row></AiSearch>"""
        self.documents["eflaw", True] = LAW_BODY.replace("연장·야간 및 휴일 근로", "복무 기록").replace(
            "시험용 제56조 문구.", "복무 상황 기록은 서면으로 남긴다.")
        with patch.object(search.semantic, "configured_encoder", return_value=None):
            result = search.search_law_articles("복무 상황 기록", "2025-12-01", limit=1)
        article, = result["data"]["articles"]
        self.assertEqual(article["article"], "제56조")
        self.assertEqual(article["effective_date"], "2025-10-01")
        self.assertEqual(article["verified"], "verified")

    def test_local_semantic_search_cannot_override_explicit_citation(self):
        with patch.object(search.semantic, "configured_encoder") as encoder:
            result = search.search_law_articles("근로기준법 제56조 복무 상황 기록", "2025-12-01", limit=1)
        self.assertEqual(result["sources"][0]["article"], "제56조")
        encoder.assert_not_called()

    def test_weak_semantic_search_omits_repealed_provisions(self):
        articles = [
            (24, {"article": "제4조", "title": "", "text": "제4조 삭제 <2025.1.1>"}),
            (0, {"article": "제5조", "title": "보관", "text": "자료를 서면으로 보존한다."}),
        ]
        with patch.object(search.semantic, "semantic_relevance", return_value=[0.89]) as score:
            results = search.ranking.rank_ungrounded("서류를 얼마 동안 남겨야 하나요", articles, object())
        self.assertEqual([item["article"] for item in results], ["제5조"])
        self.assertEqual([item["article"] for item in score.call_args.args[-1]], ["제5조"])

    def test_corroborated_official_topic_beats_cross_law_model_only_match(self):
        articles = [
            {"law": "법령 A", "article": "제1조", "title": "기록 보존", "text": "자료 유지"},
            {"law": "법령 A", "article": "제2조", "title": "기록 보존의 기간", "text": "보존 기간"},
            {"law": "법령 A", "article": "제3조", "title": "기록 보존의 예외", "text": "보존 예외"},
            {"law": "법령 B", "article": "제4조", "title": "자료 제공", "text": "요청 절차"},
        ]
        scenarios = [
            ([12, 12, 12, 0], [3.0, 0.0, 0.0, 0.0], "제1조"),  # three related API hits
            ([12, 12, 0, 0], [3.0, 0.0, 0.0, 0.0], "제4조"),  # no coherent group
            ([12, 12, 12, 0], [0.0, 0.0, 0.0, 0.0], "제4조"),  # no overlap with query
            ([12, 12, 12, 0], [3.0, 0.0, 0.0, 3.0], "제4조"),  # competitor has its own evidence
        ]
        for official, lexical, expected in scenarios:
            with (
                self.subTest(official=official, lexical=lexical),
                patch.object(search.ranking, "article_relevance", return_value=lexical),
                patch.object(search.semantic, "semantic_relevance", return_value=[0.80, 0.82, 0.81, 0.86]),
            ):
                results = search.ranking.rank_ungrounded("자료를 언제까지 유지하나요", list(zip(official, articles)),
                                                         object())
                self.assertEqual(results[0]["article"], expected)

    def test_semantic_reference_uses_only_published_material_with_article_links(self):
        retrieval = importlib.import_module("2_data_search.workplace_retrieval")
        available = {"title": "현재 안내", "summary": "공식 자료 요약", "clarifications": ["확인 사항"],
                     "aliases": ["검색에 사용하지 않는 별칭"], "law_targets": [[terms.LABOR, "제11조"]]}
        future = {**available, "title": "향후 안내", "start_date": "2026-12-10"}
        annex = {**available, "title": "향후 별표", "attachment": {"edition_effective_date": "2026-12-10"}}
        unlinked = {**available, "law_targets": []}
        with patch.object(retrieval, "_documents", return_value=[available, future, annex, unlinked]):
            self.assertEqual(retrieval.semantic_guides("2026-12-09"),
                             (("현재 안내. 공식 자료 요약 확인 사항", ((terms.LABOR, "제11조"),)),))

    def test_semantic_reference_can_recover_weak_verified_candidate(self):
        articles = [
            (0, {"law": terms.LABOR, "article": "제1조", "title": "목적", "text": "입법의 취지"}),
            (0, {"law": terms.LABOR, "article": "제2조", "title": "보존", "text": "서류를 보존한다."}),
        ]
        key = terms.LABOR, "제2조"
        with (
            patch.object(search.ranking, "article_relevance", return_value=[0.0, 0.0]),
            patch.object(search.semantic, "semantic_relevance", return_value=[0.82, 0.79]),
            patch.object(search.semantic, "reference_support", return_value=({key: 0.85}, {key: 0.86})),
            patch.object(search.ranking.semantic_reranking, "rerank_evidence",
                         return_value=search.ranking.semantic_reranking.RerankEvidence()),
        ):
            results = search.ranking.rank_ungrounded("자료를 남겨야 하나요", articles, object(),
                                                     reference_date="2026-12-09")
        self.assertEqual([a["article"] for a in results], ["제2조", "제1조"])

    def test_guide_candidate_requires_a_competitive_article_passage(self):
        reranking = search.ranking.semantic_reranking
        keys = ((terms.LABOR, "제1조"), (terms.LABOR, "제2조"))
        indices = {key: index for index, key in enumerate(keys)}
        titles = ["일반 기준", "서류의 보관", "서류의 제출"]
        focus = "서류의 보관 안내", keys
        self.assertEqual(reranking._guide_candidate(focus, indices, {0: -3.0, 1: -3.2, 2: -2.0}, titles), 1)
        self.assertIsNone(reranking._guide_candidate(focus, indices, {0: -3.9, 1: -3.6, 2: -2.0}, titles))
        self.assertEqual(reranking._guide_candidate(focus, indices, {0: -2.1, 1: -3.0, 2: -2.0}, titles), 0)

    def test_reranking_reserves_a_position_for_corroborated_evidence(self):
        candidates = [(0, {}), (12, {}), (0, {}), (0, {}), (0, {})]
        cases = [(4, [0, 2, 4, 3, 1]), (None, [0, 1, 2, 3, 4])]
        for guide_candidate, expected in cases:
            with self.subTest(guide_candidate=guide_candidate):
                order = [0, 2, 3, 1, 4]
                search.ranking._reserve_evidence(order, [0, 1], candidates, guide_candidate)
                self.assertEqual(order, expected)

    def test_first_place_uses_corroborated_guide_within_existing_top_three(self):
        reranking = search.ranking.semantic_reranking
        candidates = [(0, {"law": "법령 A"}), (0, {"law": "법령 A"}),
                      (0, {"law": "법령 A"}), (0, {"law": "법령 B"})]
        order = [0, 1, 2, 3]
        scores = {0: -2.6, 1: -2.3, 2: -2.0, 3: -1.2}
        for guide_candidate, expected in ((2, 2), (3, None)):
            with self.subTest(guide_candidate=guide_candidate):
                evidence = reranking.RerankEvidence(guide_candidate=guide_candidate, article_scores=scores,
                                                     guide_provisions=frozenset({0, guide_candidate}))
                self.assertEqual(search.ranking._first_place_candidate(
                    order, order, candidates, [0.0] * 4, evidence), expected)
        self.assertEqual(order, [0, 1, 2, 3])

    def test_first_place_keeps_supported_leader_and_uses_clear_reranker_margin(self):
        reranking = search.ranking.semantic_reranking
        candidates = [(0, {"law": "법령 A"})] * 3
        order = [0, 1, 2]
        evidence = reranking.RerankEvidence(article_scores={0: -5.0, 1: -2.9, 2: -4.6})
        promote = search.ranking._first_place_candidate
        self.assertEqual(promote(order, order, candidates, [0.0, 0.0, 0.0], evidence), 1)
        self.assertIsNone(promote(order, order, candidates, [2.0, 0.0, 0.0], evidence))
        official = [candidates[0], (12, {"law": "법령 A"}), candidates[2]]
        close = reranking.RerankEvidence(article_scores={0: -2.0, 1: -2.9, 2: -2.1})
        self.assertEqual(promote(order, order, official, [0.0, 0.0, 0.0], close), 1)

    def test_shared_heading_tiebreak_requires_clear_title_and_competitive_text(self):
        articles = [{"law": "법령 A", "title": title} for title in ("보존 기간", "보존기간", "보존 기간의 예외")]
        with patch.object(search.ranking.semantic_reranking, "title_scores", return_value=[-5.0, -5.0, -3.7]):
            choose = search.ranking._disambiguate_shared_title
            self.assertEqual(choose("추가 보존 기간", [0, 1, 2], articles, {0: -2.0, 1: -2.1, 2: -3.4}), 2)
            self.assertIsNone(choose("추가 보존 기간", [0, 1, 2], articles, {0: -2.0, 1: -2.1, 2: -3.6}))
            articles[1]["law"] = "법령 B"
            self.assertIsNone(choose("추가 보존 기간", [0, 1, 2], articles, {0: -2.0, 1: -2.1, 2: -3.4}))

    def test_provisional_contract_default_requires_two_references_and_a_clear_margin(self):
        default = terms.LABOR, "제1조"
        alternative = terms.LABOR, "제2조"
        articles = [
            {"law": terms.LABOR, "article": "제1조", "text": "서류 기재 항목"},
            {"law": terms.LABOR, "article": "제2조", "text": "문서의 보존 기간"},
        ]
        cases = [({alternative: 0.87}, [0.84, 0.88], "제2조"),
                 ({}, [0.84, 0.88], None),
                 ({alternative: 0.86}, [0.87, 0.86], None)]
        for guides, similarities, expected in cases:
            with (
                self.subTest(guides=guides, similarities=similarities),
                patch.object(search.semantic, "reference_support", return_value=({alternative: 0.86}, guides)),
                patch.object(search.semantic, "semantic_relevance", return_value=similarities),
            ):
                result = search.ranking.preferred_contract_article("서류를 남기는 기간", object(),
                                                                  "2026-12-09", articles, default)
                self.assertEqual(result["article"] if result else None, expected)

    def test_citation_parser_handles_multiple_laws_and_branch_spellings(self):
        parser = importlib.import_module("2_data_search.article_references")
        query = "「근로기준법」 제76의2조, 제56조 및 같은 법 시행령 제30조, 민법 제2조"
        self.assertEqual(parser.parse_article_references(query), [
            ("근로기준법", "제76조의2"), ("근로기준법", "제56조"),
            ("근로기준법 시행령", "제30조"), ("민법", "제2조"),
        ])
        self.assertEqual(parser.parse_article_references("제56조 및 제76조의2"), [
            ("근로기준법", "제56조"), ("근로기준법", "제76조의2"),
        ])
        self.assertEqual(parser.parse_article_references("민법상 제2조, 상법: 제3조"), [
            ("민법", "제2조"), ("상법", "제3조"),
        ])
        self.assertEqual(parser.parse_article_references("계산 방법 제56조"), [("근로기준법", "제56조")])
        self.assertEqual(parser.parse_article_references("채무자 회생 및 파산에 관한 법률 제1조"), [
            ("채무자 회생 및 파산에 관한 법률", "제1조"),
        ])

    def test_contract_clauses_do_not_replace_statutory_or_topic_search(self):
        parser = importlib.import_module("2_data_search.article_references")
        text = "「표준근로계약서」 제4조 및 제5조와 근로기준법 제56조"
        citations, documents = parser.split_question_references(text)
        self.assertEqual([(law, article) for law, article, _ in citations], [("근로기준법", "제56조")])
        self.assertEqual([item["clause"] for item in documents], ["제4조", "제5조"])
        for clause in ("제4조", "4조", "제４조"):
            with self.subTest(clause=clause):
                issue = f"㈜회사 표준근로계약서 {clause} 수습기간과 연장수당을 확인해 주세요"
                result = search.search_law_articles(issue, "2025-12-01")
                self.assertEqual(result["status"], "success")
                self.assertEqual(result["data"]["document_clauses"][0]["clause"], "제4조")
                doc = next(group for group in result["data"]["issue_links"] if group["kind"] == "document_clause")
                self.assertEqual(doc["highlights"][0]["text"], f"표준근로계약서 {clause}")
                self.assertEqual([ref["article"] for ref in result["sources"]], ["제56조"])
                self.assertEqual(parser.parse_article_references(issue), [])
        self.assertEqual(parser.parse_article_references("취업규칙 제3조. 근로기준법 제23조 확인"),
                         [("근로기준법", "제23조")])

    def test_analysis_links_question_spans_to_the_correct_law_and_case(self):
        question = "표준근로계약서 제4조의 내용, 공짜 야근과 직장 내 괴롭힘을 확인해 주세요."
        self.documents["prec", True] = """<PrecService><판결요지>공식 요지 XML 예시</판결요지>
            <참조조문>「근로기준법」 제56조</참조조문></PrecService>"""
        result = search.search_law_articles(question, "2025-12-01", ["급여·수당"], include_cases=True)
        self.assertEqual(result["status"], "success")
        groups = result["data"]["issue_links"]
        for group in groups:
            for span in group["highlights"]:
                self.assertEqual(question[span["start"]:span["end"]], span["text"])
        contract = next(group for group in groups if group["kind"] == "document_clause")
        overtime = next(group for group in groups if any(span["text"] == "공짜 야근" for span in group["highlights"]))
        bullying = next(group for group in groups if group["label"] == "직장 내 괴롭힘")
        self.assertEqual(contract["highlights"][0]["text"], "표준근로계약서 제4조")
        self.assertEqual([ref["article"] for ref in overtime["law_refs"]], ["제56조"])
        self.assertTrue(overtime["clarifications"])
        self.assertEqual([case["case_no"] for case in overtime["precedents"]], ["2025다123"])
        self.assertEqual([ref["article"] for ref in bullying["law_refs"]], ["제76조의2"])
        self.assertFalse(bullying["precedents"])
        self.assertEqual(bullying["case_status"], "empty")
        self.assertFalse(any(question in call.get("query", "") for call in self.requests if call["target"] == "prec"))

    def test_p4_default_search_supplies_case_queries_without_fetching_cases(self):
        result = search.search_law_articles("공짜 야근", "2025-12-01")
        issue = result["data"]["issue_links"][0]
        self.assertEqual(issue["case_query"], "근로기준법 제56조")
        self.assertEqual(issue["case_status"], "not_requested")
        self.assertFalse({"prec", "moelCgmExpc"} & {call["target"] for call in self.requests})

    def test_mixed_citation_and_workplace_issue_return_separate_article_groups(self):
        question = "근로기준법 제56조도 궁금하고 회사에서 태움을 당했어요."
        result = search.search_law_articles(question, "2025-12-01", include_cases=True)
        self.assertEqual(result["status"], "success")
        self.assertEqual([row["article"] for row in result["sources"]], ["제56조", "제76조의2"])
        citation, bullying = result["data"]["issue_links"]
        self.assertEqual(citation["kind"], "citation")
        self.assertEqual(bullying["highlights"][0]["text"], "태움")
        self.assertEqual(bullying["law_refs"][0]["article"], "제76조의2")
        self.assertTrue(bullying["clarifications"])
        self.assertEqual([case["case_no"] for case in citation["precedents"]], ["2025다123"])
        self.assertFalse(bullying["precedents"])
        self.requests.clear()
        drf.clear_cache()  # 캐시 적중 대신 실제 조회어를 확인한다.
        fetch.search_precedents(question)
        self.assertEqual({call.get("query") for call in self.requests if call["target"] == "prec" and "query" in call},
                         {'"근로기준법 제56조"', '"근로기준법 제76조의2"', '"직장 내 괴롭힘"'})

    def test_bullying_precedent_keyword_requires_an_official_topic_match(self):
        request = self._request

        def response_for_query(http_request, **options):
            result = request(http_request, **options)
            params = self.requests[-1]
            if params["target"] == "prec" and params.get("query") == '"직장 내 괴롭힘"':
                return FakeHTTPResponse("""<PrecSearch>
                    <prec><판례일련번호>201</판례일련번호><사건번호>2020다1</사건번호>
                    <사건명>시험 손해배상</사건명></prec>
                    <prec><판례일련번호>202</판례일련번호><사건번호>2020다2</사건번호>
                    <사건명>시험 손해배상</사건명></prec></PrecSearch>""")
            if params.get("ID") == "201":
                return FakeHTTPResponse("""<PrecService><판시사항>계약의 효력</판시사항>
                    <판례내용>원고가 직장 내 괴롭힘을 주장한다.</판례내용></PrecService>""")
            if params.get("ID") == "202":
                return FakeHTTPResponse("""<PrecService><판시사항>직장 내 괴롭힘으로 인한 손해배상</판시사항>
                    <참조조문>민법 제750조</참조조문></PrecService>""")
            return result

        self.open.side_effect = response_for_query
        result = fetch.search_precedents("근로기준법 제56조도 궁금하고 회사에서 태움을 당했어요")
        cases = {item["case_no"]: item for item in result["data"]["precedents"]}
        self.assertEqual(set(cases), {"2025다123", "2020다2"})
        self.assertEqual(cases["2020다2"]["related_articles"], [
            {"law": "근로기준법", "article": "제76조의2", "match": "topic"},
        ])
        self.assertIn("제56조", {ref["article"] for ref in cases["2025다123"]["related_articles"]})

    def test_historical_reference_is_classified_under_its_stated_successor(self):
        self.documents["moelCgmExpc", True] = """<CgmExpc>
            <관련법령>근로기준법 제56조</관련법령>
            <회답>출장의 근로시간은 「근로기준법」 제56조[현 「근로기준법」 제58조]제1항을 따른다.</회답>
            </CgmExpc>"""
        for query in ("근로기준법 제56조", "연장근로"):
            with self.subTest(query=query):
                result = fetch.search_precedents(query, limit=1)
                cases = result["data"]["administrative_cases"]
                self.assertFalse(any(ref["article"] == "제56조" for item in cases for ref in item["related_articles"]))
                if query.startswith("근로기준법"):
                    self.assertFalse(cases)
        result = fetch.search_precedents("근로기준법 제58조", limit=1)
        item, = result["data"]["administrative_cases"]
        self.assertEqual(item["related_articles"], [{"law": "근로기준법", "article": "제58조", "match": "citation"}])

    def test_old_article_that_maps_to_current_56_is_retained(self):
        self.documents["moelCgmExpc", True] = """<CgmExpc><회답>
            「근로기준법」 제55조[현 제56조]는 연장근로 가산임금에 관한 조항이다.
            </회답></CgmExpc>"""
        result = fetch.search_precedents("근로기준법 제56조", limit=1)
        item, = result["data"]["administrative_cases"]
        self.assertEqual(item["related_articles"], [{"law": "근로기준법", "article": "제56조", "match": "citation"}])

    def test_renumbered_article_does_not_hide_a_separate_current_citation(self):
        self.documents["moelCgmExpc", True] = """<CgmExpc><회답>
            출장에는 근로기준법 제56조(현행 제58조)를 설명하고,
            현행 「근로기준법」 제56조에 따른 가산임금도 별도로 검토한다.
            </회답></CgmExpc>"""
        result = fetch.search_precedents("근로기준법 제56조", limit=1)
        item, = result["data"]["administrative_cases"]
        self.assertEqual({(ref["article"], ref["match"]) for ref in item["related_articles"]},
                         {("제56조", "citation"), ("제58조", "citation")})

    def test_out_of_scope_question_returns_notice_without_lookup(self):
        for issue in ("이혼 합의금은 얼마인가요", "교통사고 합의금을 받고 싶어요", "상속 포기는 어떻게 하나요",
                      "상가 임대차 보증금을 못 돌려받았어요"):
            with self.subTest(issue=issue):
                result = search.search_law_articles(issue, "2025-12-01")
                self.assertEqual(result["status"], "empty")
                self.assertEqual(result["data"]["articles"], [])
                self.assertEqual(result["data"]["out_of_scope"]["reason"], "question")
        self.assertFalse(self.requests)

    def test_out_of_scope_citation_reports_notice_with_unsupported_reference(self):
        result = search.search_law_articles("주택임대차보호법 제3조", "2025-12-01")
        self.assertEqual(result["status"], "empty")
        self.assertEqual(result["data"]["out_of_scope"]["reason"], "citation")
        self.assertEqual(result["data"]["out_of_scope"]["detected"], ["주택임대차보호법 제3조"])
        self.assertEqual(result["data"]["unsupported_references"],
                         [{"law": "주택임대차보호법", "article": "제3조"}])
        self.assertFalse(self.requests)

    def test_supported_law_question_is_not_marked_out_of_scope(self):
        result = search.search_law_articles("야근비를 안 줬어요", "2025-12-01")
        self.assertNotIn("out_of_scope", result["data"])
        result = search.search_law_articles("산재로 다쳤는데 회사가 공상으로 처리하래요", "2025-12-01")
        self.assertNotIn("out_of_scope", result["data"])

    def test_workplace_issue_survives_an_out_of_scope_citation(self):
        result = search.search_law_articles("민법 제2조도 궁금하고 회사에서 태움을 당했어요.", "2025-12-01")
        self.assertEqual(result["data"]["unsupported_references"], [{"law": "민법", "article": "제2조"}])
        self.assertEqual([row["article"] for row in result["sources"]], ["제76조의2"])

    def test_highlight_preserves_full_width_ot_and_original_positions(self):
        issue = "📄 ㈜회사에서 고정ＯＴ랑 고정 OT를 안내받았어요."
        result = search.search_law_articles(issue, "2025-12-01")
        overtime = next(group for group in result["data"]["issue_links"]
                        if any(span["text"] == "고정ＯＴ" for span in group["highlights"]))
        self.assertEqual([span["text"] for span in overtime["highlights"]], ["고정ＯＴ", "고정 OT"])
        for span in overtime["highlights"]:
            self.assertEqual(issue[span["start"]:span["end"]], span["text"])
        self.assertEqual(overtime["law_refs"][0]["article"], "제56조")

    def test_both_endpoints_report_unsupported_citation_without_lookup(self):
        expected = [{"law": "민법", "article": "제2조"}]
        law = search.search_law_articles("민법 제2조", "2025-12-01")
        cases = fetch.search_precedents("민법 제2조")
        for result in (law, cases):
            self.assertEqual(result["status"], "empty")
            self.assertEqual(result["sources"], [])
            self.assertEqual(result["data"]["unsupported_references"], expected)
        self.assertFalse(self.requests)

    def test_mixed_citations_keep_correct_law_when_querying_precedents(self):
        issue = "민법 제2조, 근로기준법 제55조, 근로기준법 시행령 제30조"
        result = fetch.search_precedents(issue)
        queries = {call.get("query") for call in self.requests if call["target"] == "prec"}
        self.assertIn('"근로기준법 제55조"', queries)
        self.assertIn('"근로기준법 시행령 제30조"', queries)
        self.assertNotIn('"근로기준법 시행령 제55조"', queries)
        self.assertEqual(result["data"]["unsupported_references"], [{"law": "민법", "article": "제2조"}])

    def test_branch_spelling_reaches_normalized_article_lookup(self):
        with patch.object(drf, "today_in_korea", return_value=date(2025, 12, 1)):
            result = fetch.fetch_law_article("근로기준법", "제76의2조")
        self.assertEqual(result["data"]["article"], "제76조의2")
        self.assertEqual(self.requests[-1]["JO"], "007602")

    def test_short_workplace_aliases_handle_word_boundaries(self):
        retrieval = importlib.import_module("2_data_search.workplace_retrieval")
        examples = {"출장 일비": "business-trip-expense", "출장일비": "business-trip-expense",
                    "일비를 못 받았어요": "business-trip-expense", "회사가 공상": "employer-injury-payment"}
        for issue, source_id in examples.items():
            with self.subTest(issue=issue):
                context = retrieval.retrieve_workplace_context(issue)
                self.assertIn(source_id, {match["source_id"] for match in context["matches"]})
        for issue in ("공상과학 영화", "휴일 비용"):
            with self.subTest(issue=issue):
                self.assertEqual(retrieval.retrieve_workplace_context(issue)["matches"], [])

    def test_statutory_annexes_return_verified_structured_fields(self):
        retrieval = importlib.import_module("2_data_search.workplace_retrieval")
        for query, expected_id in (
            ("직원이 4명인 곳도 주휴수당 주나요", "small-workplace-annex"),
            ("파트타임 연차를 어떻게 환산하나요", "part-time-employment-annex"),
        ):
            with self.subTest(query=query):
                result = search.search_law_articles(query, "2025-12-01")
                documents = result["data"]["retrieval_context"]["evidence"]
                selected = next(item for item in documents if item["id"] == expected_id)
                self.assertEqual(selected["attachment"]["edition_effective_date"], "2025-10-23")
        annex1, = retrieval.retrieve_workplace_context("근로기준법 시행령 별표 1", "2025-10-23")["evidence"]
        covered = {row["article"]: row["listed_in_annex"] for row in annex1["attachment"]["rules"]["related_cases"]}
        self.assertTrue(covered["제55조 제1항"])
        self.assertFalse(covered["제56조"])
        annex2, = retrieval.retrieve_workplace_context("근로기준법 시행령 별표 2", "2025-10-23")["evidence"]
        self.assertEqual(annex2["attachment"]["rules"]["annual_leave_hours"]["hours_per_day"], 8)
        self.assertEqual(annex2["attachment"]["rules"]["annual_leave_hours"]["fractional_hour_rounding"], "up")

    def test_later_annex_snapshot_and_wrong_annex_numbers_are_not_returned(self):
        retrieval = importlib.import_module("2_data_search.workplace_retrieval")
        for query, day in (
            ("근로기준법 시행령 별표 2", "2025-10-22"),
            ("근로기준법 시행령 별표 10", "2025-12-01"),
            ("산업재해보상보험법 시행령 별표 2", "2025-12-01"),
        ):
            with self.subTest(query=query, day=day):
                context = retrieval.retrieve_workplace_context(query, day)
                self.assertFalse(any(item["source_type"] == "statutory_annex" for item in context["evidence"]))

    def test_employment_benefit_search_links_eligibility_articles_and_annex(self):
        self._rank_fixtures()
        fixtures = {
            "201": (terms.EMPLOYMENT_INSURANCE, ("40", "41", "43", "58")),
            "202": (terms.EMPLOYMENT_INSURANCE_RULE, ("101",)),
        }
        for mst, (law, numbers) in fixtures.items():
            listing = self.documents[("eflaw", False)]
            self.documents[("eflaw", False)] = listing.replace(
                "</LawSearch>", f"<law><법령일련번호>{mst}</법령일련번호><법령명한글>{law}</법령명한글>"
                "<시행일자>20251101</시행일자><공포일자>20250501</공포일자>"
                "<공포번호>20100</공포번호></law></LawSearch>",
            )
            rows = "".join(f"<조문단위><조문번호>{number}</조문번호><조문내용>시험용 제{number}조</조문내용>"
                           "</조문단위>" for number in numbers)
            self.documents[("eflaw", True)][mst] = (
                f"<법령><기본정보><시행일자>20251101</시행일자></기본정보><조문>{rows}</조문></법령>"
            )
        cases = (
            ("경영상 권고사직을 받았어요", terms.EMPLOYMENT_INSURANCE, "제58조"),
            ("계약이 만료됐어요", terms.EMPLOYMENT_INSURANCE_RULE, "제101조"),
            ("계약만료로 퇴사하면 실업급여를 받을 수 있나요", terms.EMPLOYMENT_INSURANCE_RULE, "제101조"),
            ("계약서에 적힌 마지막 날까지 일했고 회사에서 연장 제안을 받은 적 없이 끝났어요. "
             "계약만료로 실업급여를 신청할 때 무슨 기준을 보나요?", terms.EMPLOYMENT_INSURANCE_RULE, "제101조"),
            ("자진퇴사할 때 임금체불이 정당한 이직 사유인가요", terms.EMPLOYMENT_INSURANCE_RULE, "제101조"),
            ("고용보험법 시행규칙 제101조", terms.EMPLOYMENT_INSURANCE_RULE, "제101조"),
        )
        for question, law, article in cases:
            with self.subTest(question=question):
                result = search.search_law_articles(question, "2025-12-01")
                self.assertEqual(result["status"], "success")
                source = result["sources"][0]
                self.assertEqual((source["law"], source["article"], source["verified"]), (law, article, "verified"))
                evidence = result["data"]["retrieval_context"]["evidence"]
                annex = next(item["attachment"] for item in evidence
                             if item["id"] == "employment-justified-separation-annex")
                items = annex["rules"]["items"]
                self.assertEqual(len(items), 14)
                self.assertEqual({row["number"] for row in items}, {"3의2", *map(str, range(1, 14))})
                self.assertEqual(items[0]["subitems"]["나"], "임금체불")
                if "계약서" in question:
                    self.assertFalse((result["data"].get("analytics_plan") or {}).get("standard_contract"))

        combined = search.search_law_articles("표준근로계약서 제4조와 계약만료 실업급여를 확인해 주세요", "2025-12-01")
        self.assertEqual(combined["data"]["analytics_plan"]["standard_contract"]["article"], "제17조")
        self.assertTrue(any(ref["article"] == "제101조" for ref in combined["sources"]))

    def test_employment_annex_matches_edition_and_reason_context(self):
        retrieval = importlib.import_module("2_data_search.workplace_retrieval")
        annex_id = "employment-justified-separation-annex"
        for query, day, expected in (
            ("고용보험법 시행규칙 별표 2", "2024-07-01", True),
            ("고용보험법 시행규칙 별표 2", "2024-06-30", False),
            ("고용보험법 시행규칙 별표 2의2", "2026-12-10", False),
            ("임금체불이 계속돼서 제가 그만두면 실업급여가 될까요", "2026-12-10", True),
            ("임금체불 신고 어디에 해요", "2026-12-10", False),
        ):
            with self.subTest(query=query, day=day):
                evidence = retrieval.retrieve_workplace_context(query, day)["evidence"]
                self.assertEqual(any(item["id"] == annex_id for item in evidence), expected)

    def test_employment_forms_share_codes_and_retrieve_the_correct_correction_route(self):
        retrieval = importlib.import_module("2_data_search.workplace_retrieval")
        loss_form = "employment-insurance-loss-form"
        confirmation = "employment-separation-confirmation-form"
        loss_correction = "employment-insurance-loss-correction"
        confirmation_correction = "employment-separation-confirmation-correction"
        for query, included, excluded in (
            ("이직확인서에 적힌 코드 23이 잘못됐어요", confirmation_correction, loss_correction),
            ("상실신고서에 적힌 코드 32는 어떻게 정정하나요?", loss_correction, confirmation_correction),
            ("두 서류에 퇴사사유가 달라요. 이직확인서와 상실신고서를 정정할 수 있나요?", None, None),
        ):
            with self.subTest(query=query):
                evidence = {item["id"]: item for item in
                            retrieval.retrieve_workplace_context(query, "2026-12-10")["evidence"]}
                codes = evidence[loss_form]["attachment"]["rules"]["codes"]
                self.assertEqual(set(codes), {"11", "12", "22", "23", "26", "31", "32", "41", "42"})
                self.assertIn("징계해고", codes["26"])
                self.assertIn("계약기간 만료", codes["32"])
                if included:
                    self.assertIn(included, evidence)
                    self.assertNotIn(excluded, evidence)
                else:
                    self.assertIn(loss_correction, evidence)
                    self.assertIn("근로복지공단", evidence[loss_correction]["summary"])
                    self.assertIn("고용센터", evidence[confirmation_correction]["summary"])
                    self.assertEqual(evidence[confirmation]["attachment"]["rules"]["reason_code_reference"],
                                     loss_form)

    def test_employment_correction_limits_evidence_to_the_explicitly_selected_form(self):
        retrieval = importlib.import_module("2_data_search.workplace_retrieval")
        confirmation = "employment-separation-confirmation-correction"
        loss = "employment-insurance-loss-correction"
        for question, expected in (
            ("이직확인서만 정정하려고 합니다. 상실신고서는 이미 맞습니다.", {confirmation}),
            ("상실신고서만 정정할게요. 이직확인서는 맞게 기재됐어요.", {loss}),
            ("상실신고서는 잘못된 내용이 없고 이직확인서만 고쳐 주세요.", {confirmation}),
            ("이직확인서에 적힌 내용만 수정해 주세요. 상실신고서는 정확합니다.", {confirmation}),
            ("이직확인서와 상실신고서를 모두 정정해 주세요.", {confirmation, loss}),
        ):
            with self.subTest(question=question):
                result = retrieval.retrieve_workplace_context(question, "2026-12-10")
                self.assertEqual({row["id"] for row in result["evidence"]} & {confirmation, loss}, expected)
                self.assertEqual({row["source_id"] for row in result["matches"]} & {confirmation, loss}, expected)

    def test_injury_claim_returns_official_form_and_evidence_windows(self):
        result = search.search_law_articles("산재 휴업급여 청구서와 구비서류", "2025-12-01")
        context = result["data"]["retrieval_context"]
        form, = [item for item in context["evidence"] if item["source_type"] == "official_form"]
        self.assertEqual(form["attachment"]["number"], "별지 제7호 서식")
        self.assertEqual([item["window_months"] for item in form["attachment"]["attachments"]], [4, 12])
        injury, = result["data"]["analytics_plan"]["calculations"]
        self.assertEqual(injury["calc_type"], "injury")

    def test_industrial_accident_annexes_return_schedule_data_and_plans(self):
        result = search.search_law_articles("산재보험법 별표 2·3", "2026-12-07")
        evidence = {item["id"]: item["attachment"] for item in result["data"]["retrieval_context"]["evidence"]}
        disability = evidence["injury-disability-annex"]["rules"]
        grades = disability["grades"]
        self.assertEqual([row["grade"] for row in grades], list(range(1, 15)))
        self.assertEqual(grades[6], {"grade": 7, "annual_pension_days": 138, "lump_sum_days": 616})
        self.assertEqual(grades[7], {"grade": 8, "annual_pension_days": None, "lump_sum_days": 495})
        self.assertEqual(grades[-1]["lump_sum_days"], 55)
        survivor = evidence["injury-survivor-annex"]["rules"]
        self.assertEqual((survivor["pension_annual_basis_days"], survivor["pension_base_percent"],
                          survivor["pension_additional_percent_per_qualifying_person"],
                          survivor["pension_additional_percent_cap"], survivor["lump_sum_days"]),
                         (365, 47, 5, 20, 1300))
        plans = result["data"]["analytics_plan"]["calculations"]
        self.assertEqual({(row["calc_type"], row["m3_status"]) for row in plans},
                         {("injury_disability", "pending"), ("injury_survivor", "pending")})

    def test_accident_annex_snapshot_and_number_boundaries(self):
        retrieval = importlib.import_module("2_data_search.workplace_retrieval")
        for query, date in (
            ("산재보험법 별표 2·3", "2026-06-30"),
            ("산재보험법 별표 23", "2026-12-07"),
            ("산재보험법 별표 2의2", "2026-12-07"),
        ):
            with self.subTest(query=query, date=date):
                self.assertEqual(retrieval.retrieve_workplace_context(query, date)["evidence"], [])

    def test_workplace_aliases(self):
        examples = {"월급이 밀렸어요": "임금체불", "퇴직금이 궁금해": "퇴직금",
                    "알바 중 작업하다가 다쳤고 산재 신청을": "업무상 재해",
                    "쉬는 시간이 없어요": "휴게시간", "갑자기 잘렸어요": "해고"}
        for issue, expected in examples.items():
            with self.subTest(issue=issue):
                self.assertEqual(terms.matched_topics(issue)[0].legal, expected)

    def test_repeated_search_reuses_cached_responses(self):
        first = search.search_law_articles("야근비를 못 받았어요", "2025-12-01", limit=1)
        calls = len(self.requests)
        self.assertGreater(calls, 0)
        second = search.search_law_articles("야근비를 못 받았어요", "2025-12-01", limit=1)
        self.assertEqual(first["sources"], second["sources"])
        self.assertEqual(len(self.requests), calls)
        self.assertGreater(drf.cache_stats()["hits"], 0)

    def test_cache_stays_bounded_and_expires(self):
        cache = drf.ResponseCache(max_entries=2, max_bytes=10)
        cache.put(("a",), b"1234", 60)
        cache.put(("b",), b"5678", 60)
        cache.put(("c",), b"90", 60)
        self.assertIsNone(cache.get(("a",)))
        self.assertEqual(cache.get(("c",)), b"90")
        cache.put(("d",), b"x" * 11, 60)
        self.assertIsNone(cache.get(("d",)))
        cache.put(("e",), b"ok", -1)
        self.assertIsNone(cache.get(("e",)))

    def test_transient_failure_is_retried_once(self):
        delegate = self.open.side_effect
        attempts = {"body": 0}

        def flaky(request, **options):
            if "lawService" in request.full_url:
                attempts["body"] += 1
                if attempts["body"] == 1:
                    raise URLError("temporary")
            return delegate(request, **options)

        self.open.side_effect = flaky
        result = search.search_law_articles("근로기준법 제56조", "2025-12-01")
        self.assertEqual(result["status"], "success")
        self.assertEqual(attempts["body"], 2)
        self.assertNotIn("warnings", result["data"])

    def test_partial_failure_marks_the_response_degraded(self):
        self.documents["dlytrmRlt", True] = "<Response><result>인증 실패</result></Response>"
        result = search.search_law_articles("야근비", "2025-12-01")
        self.assertEqual(result["status"], "success")
        self.assertTrue(result["data"]["degraded"]["partial"])
        self.assertTrue(result["data"]["degraded"]["reasons"])
        self.assertEqual(result["sources"][0]["article"], "제56조")

    def test_precedent_reference_date_drops_later_decisions(self):
        self.documents["prec", False] = """<PrecSearch><prec>
            <판례일련번호>123</판례일련번호><사건번호>2026다123</사건번호>
            <사건명>시험 판례</사건명><선고일자>20261219</선고일자></prec></PrecSearch>"""
        self.documents["moelCgmExpc", False] = "<CgmExpc><totalCnt>0</totalCnt></CgmExpc>"
        before = fetch.search_precedents("근로기준법 제56조", 1, "2026-11-01")
        self.assertEqual(before["status"], "empty")
        self.assertEqual(before["data"]["reference_date"], "2026-11-01")
        after = fetch.search_precedents("근로기준법 제56조", 1, "2026-12-31")
        self.assertEqual([item["case_no"] for item in after["data"]["precedents"]], ["2026다123"])

    def test_precedent_reference_date_is_validated(self):
        result = fetch.search_precedents("연장근로", 1, "2026-13-01")
        self.assertEqual(result["status"], "error")
        self.assertFalse(self.requests)

    def test_precedent_tool_reports_the_requested_reference_date(self):
        body = fetch.search_precedents("근로기준법 제56조", limit=1, reference_date="2025-12-01")
        self.assertEqual(body["status"], "success")
        self.assertEqual(body["data"]["reference_date"], "2025-12-01")

    def test_golden_set_is_well_formed(self):
        evaluate = importlib.import_module("2_data_search.evaluation.evaluate")
        cases = evaluate.load_cases()
        self.assertGreaterEqual(len(cases), 40)
        self.assertEqual({case["split"] for case in cases}, {"core", "holdout"})
        self.assertEqual(evaluate.validate_cases(cases), [])

    def test_blind_set_is_locked_and_separate_from_tuning_set(self):
        evaluate = importlib.import_module("2_data_search.evaluation.evaluate")
        blind = evaluate.load_blind_cases()
        self.assertGreaterEqual(len(blind), 20)
        self.assertEqual(evaluate.validate_cases(blind), [])
        self.assertEqual(evaluate.verify_blind_lock(blind), [])
        self.assertEqual({case["split"] for case in blind}, {"blind"})
        tuning_ids = {case["id"] for case in evaluate.load_cases()}
        self.assertFalse(tuning_ids & {case["id"] for case in blind})
        scope = importlib.import_module("2_data_search.scope_guard")
        for case in blind:
            if case.get("expect_out_of_scope"):
                self.assertIsNotNone(scope.excluded(case["question"], [], [], [], []))
            else:
                self.assertIsNone(scope.excluded(case["question"], [], [], [], []))

    def test_blind_lock_detects_changed_expectations(self):
        evaluate = importlib.import_module("2_data_search.evaluation.evaluate")
        blind = evaluate.load_blind_cases()
        changed = [{**blind[0], "expect_any": ["제1조"]}, *blind[1:]]
        self.assertTrue(evaluate.verify_blind_lock(changed))

    def test_blind_contamination_matches_recorded_overlaps(self):
        """블라인드의 겹침은 기록과 정확히 같아야 하고, 새로 늘어나면 실패한다."""
        evaluate = importlib.import_module("2_data_search.evaluation.evaluate")
        blind = evaluate.load_blind_cases()
        recorded = json.loads(evaluate.CONTAMINATION_PATH.read_text(encoding="utf-8"))["recorded"]
        self.assertEqual(sorted(evaluate.blind_contamination(blind)), sorted(recorded))
        self.assertEqual(evaluate.blind_contamination_problems(blind), [])
        # 조합 규칙이 블라인드에 발동하는 문항은 지표에서 따로 세야 한다.
        self.assertTrue(evaluate.blind_contaminated_ids(blind))

    def test_blind_questions_are_not_tuning_duplicates(self):
        evaluate = importlib.import_module("2_data_search.evaluation.evaluate")
        problems = evaluate.blind_duplicate_problems(evaluate.load_blind_cases(),
                                                    evaluate.load_cases())
        self.assertEqual(problems, [])

    def test_blind_plain_legal_terms_are_general_vocabulary(self):
        """예외 목록이 블라인드 전용 현장어를 숨기는 통로가 되지 않게 검증한다."""
        evaluate = importlib.import_module("2_data_search.evaluation.evaluate")
        golden_text = " ".join(terms.compact(case["question"]) for case in evaluate.load_cases())
        law_names = [terms.compact(name) for name in terms.LABOR_LAWS]
        topic_vocab = [terms.compact(topic.everyday) for topic in terms.TOPICS]
        topic_vocab += [terms.compact(topic.legal) for topic in terms.TOPICS]
        loose = [word for word in evaluate.PLAIN_LEGAL_TERMS
                 if len(word) < 2
                 or (word not in golden_text
                     and not any(word in name for name in law_names)
                     and not any(word in vocab for vocab in topic_vocab))]
        self.assertEqual(loose, [])

    def test_blind_signal_check_catches_planted_signals(self):
        evaluate = importlib.import_module("2_data_search.evaluation.evaluate")
        planted = [{"id": "short-alias", "question": "가불한 돈을 월급에서 뺐어요"},
                   {"id": "particle-alias", "question": "계약서를 보관해야 하나요"}]
        reused = evaluate.blind_reuse_problems(planted)
        self.assertTrue(any("'가불'" in item for item in reused), reused)
        self.assertTrue(any("'계약서보관'" in item for item in reused), reused)

    def test_blind_signal_check_covers_combination_rule(self):
        """조합 규칙의 판별어와 규칙 발동도 블라인드 재사용 검사에 걸린다."""
        evaluate = importlib.import_module("2_data_search.evaluation.evaluate")
        planted = [{"id": "combo", "question": "임신 중인데 야간근무를 시킵니다"},
                   {"id": "context-only", "question": "야간에 일하면 수당이 더 붙나요"}]
        findings = evaluate.blind_contamination(planted)
        self.assertTrue(any("조합 판별어(근로기준법 제70조)" in item and "'임신'" in item
                            for item in findings), findings)
        self.assertTrue(any("조합 규칙이 근로기준법 제70조" in item for item in findings), findings)
        # 기록에 없는 겹침은 --validate를 실패시키는 문제로 보고된다.
        self.assertTrue(evaluate.blind_contamination_problems(planted))
        # 맥락어('야간')만 있고 판별어가 없는 문항은 조합이 발동하지 않는다.
        self.assertFalse([item for item in findings if item.startswith("context-only")], findings)

    def test_evidence_ladder_keeps_classes_apart(self):
        """근거 클래스는 10점 밴드로 나뉘고, 밴드 바닥은 아래 밴드 천장보다 높아야 한다."""
        bands = (("명시 인용", search.SCORE_EXPLICIT, search.SCORE_EXPLICIT),
                 ("표준계약서", search.SCORE_CONTRACT, search.SCORE_CONTRACT),
                 ("현장 표현 별칭", search.SCORE_ALIAS, search.SCORE_ALIAS_FLOOR),
                 ("개념 조합", search.SCORE_COMBINATION, search.SCORE_COMBINATION_FLOOR),
                 ("검색어만", search.SCORE_KEYWORD, search.SCORE_KEYWORD_FLOOR),
                 ("쟁점 사전", search.SCORE_TOPIC, search.SCORE_TOPIC_FLOOR),
                 ("계산 기본값", search.SCORE_CALCULATION, search.SCORE_CALCULATION_FLOOR),
                 ("공식 후보", search.SCORE_OFFICIAL_TOP, search.SCORE_OFFICIAL_FLOOR))
        for upper, lower in zip(bands, bands[1:]):
            with self.subTest(upper=upper[0], lower=lower[0]):
                self.assertGreater(upper[2], lower[1])
        for name, top, floor in bands:
            with self.subTest(band=name):
                self.assertLessEqual(top - floor, 16)
        self.assertGreaterEqual(search.SCORE_STEP, 2)

    def test_document_set_is_well_formed_and_separate(self):
        evaluate = importlib.import_module("2_data_search.evaluation.evaluate")
        documents = evaluate.load_document_cases()
        self.assertGreaterEqual(len(documents), 20)
        self.assertEqual({case["kind"] for case in documents}, {"contract", "payslip"})
        self.assertEqual(evaluate.validate_cases(documents), [])
        self.assertTrue(all(case["question"] == case["text"] for case in documents))
        self.assertEqual(evaluate.document_duplicate_problems(
            documents, evaluate.load_cases() + evaluate.load_blind_cases()), [])

    def test_independent_blind_set_is_locked_and_has_no_overlap(self):
        """새 블라인드는 조합 판별어·튜닝 신호와 한 곳도 겹치지 않아야 한다."""
        evaluate = importlib.import_module("2_data_search.evaluation.evaluate")
        cases = evaluate.load_blind_cases(evaluate.INDEPENDENT_PATH)
        self.assertGreaterEqual(len(cases), 20)
        self.assertEqual(evaluate.validate_cases(cases), [])
        self.assertEqual(evaluate.verify_blind_lock(cases, evaluate.INDEPENDENT_LOCK_PATH), [])
        self.assertEqual(evaluate.blind_contamination(cases), [])
        self.assertEqual(evaluate.blind_contaminated_ids(cases), set())
        self.assertEqual(evaluate.blind_duplicate_problems(
            cases, evaluate.load_cases() + evaluate.load_blind_cases()), [])
        scope = importlib.import_module("2_data_search.scope_guard")
        for case in cases:
            if case.get("expect_out_of_scope"):
                self.assertIsNotNone(scope.excluded(case["question"], [], [], [], []))
            else:
                self.assertIsNone(scope.excluded(case["question"], [], [], [], []))
        self.assertTrue(evaluate.verify_blind_lock(
            [{**cases[0], "expect_any": ["제1조"]}, *cases[1:]], evaluate.INDEPENDENT_LOCK_PATH))

    def test_fresh_blind_set_is_locked_and_uses_no_signal(self):
        """새 블라인드는 지금 별칭·조합 판별어·구조 신호를 하나도 건드리지 않아야 한다."""
        evaluate = importlib.import_module("2_data_search.evaluation.evaluate")
        cases = evaluate.load_blind_cases(evaluate.FRESH_PATH)
        self.assertEqual(len(cases), 20)
        self.assertEqual(evaluate.validate_cases(cases), [])
        self.assertEqual(evaluate.verify_blind_lock(cases, evaluate.FRESH_LOCK_PATH), [])
        self.assertEqual(evaluate.blind_contamination(cases), [])
        self.assertEqual(evaluate.structural_hits(cases), [])
        scope = importlib.import_module("2_data_search.scope_guard")
        for case in cases:
            if case.get("expect_out_of_scope"):
                self.assertIsNotNone(scope.excluded(case["question"], [], [], [], []))
            else:
                self.assertIsNone(scope.excluded(case["question"], [], [], [], []))
        others = (evaluate.load_cases() + evaluate.load_blind_cases()
                  + evaluate.load_blind_cases(evaluate.INDEPENDENT_PATH))
        self.assertEqual(evaluate.blind_duplicate_problems(cases, others), [])
        self.assertTrue(evaluate.verify_blind_lock(
            [{**cases[0], "expect_any": ["제1조"]}, *cases[1:]], evaluate.FRESH_LOCK_PATH))

    def test_scope_consistency_helper_returns_no_problems(self):
        """범위 일관성 헬퍼가 튜닝·블라인드 세트에서 문제를 내지 않아야 한다."""
        evaluate = importlib.import_module("2_data_search.evaluation.evaluate")
        reference_date = "2026-12-08"
        self.assertEqual(evaluate.scope_consistency_problems(
            evaluate.load_cases(), "튜닝셋", reference_date), [])
        self.assertEqual(evaluate.scope_consistency_problems(
            evaluate.load_blind_cases(), "고정 블라인드", reference_date), [])
        self.assertEqual(evaluate.scope_consistency_problems(
            evaluate.load_blind_cases(evaluate.INDEPENDENT_PATH), "독립 블라인드", reference_date), [])
        self.assertEqual(evaluate.scope_consistency_problems(
            evaluate.load_blind_cases(evaluate.FRESH_PATH), "새 블라인드", reference_date), [])

    def test_fail_under_blind_gate_uses_clean_rate(self):
        """--fail-under-blind는 전체 블라인드가 아니라 겹치지 않는 문항의 hit@1에 적용된다."""
        evaluate = importlib.import_module("2_data_search.evaluation.evaluate")
        blind = evaluate.load_blind_cases()
        contaminated = evaluate.blind_contaminated_ids(blind)
        scored_clean = [item for item in blind
                        if item["id"] not in contaminated and item.get("expect_any")]
        self.assertTrue(contaminated)

        def run(spoiled):
            def fake(question, *_args, **_kwargs):
                case = next(item for item in blind if item["question"] == question)
                if case.get("expect_out_of_scope"):
                    return {"status": "empty",
                            "data": {"articles": [], "out_of_scope": {"reason": "question"}}}
                if case["id"] in contaminated or case["id"] in spoiled:
                    article = {"law": "근로기준법", "article": "제1조"}
                else:
                    article = {"law": case["expect_law"], "article": case["expect_any"][0]}
                return {"status": "success", "data": {"articles": [article]}}

            out = io.StringIO()
            with patch.object(evaluate.search, "search_law_articles", side_effect=fake), \
                    contextlib.redirect_stdout(out):
                code = evaluate.main(["--blind-only", "--reference-date", "2026-12-08",
                                      "--fail-under-blind", "1.0"])
            summary = json.loads([line for line in out.getvalue().splitlines()
                                  if line.startswith("{")][-1])
            return code, summary

        # 겹치는 문항을 모두 틀려도 독립 문항이 다 맞으면 기준(1.0)을 통과한다.
        code, summary = run(spoiled=set())
        self.assertLess(summary["blind"]["hit_at_1_rate"], 1.0)
        self.assertEqual(summary["blind_clean"]["hit_at_1_rate"], 1.0)
        self.assertEqual(code, 0)
        # 독립 문항 하나가 틀리면 같은 기준에서 실패한다.
        code, summary = run(spoiled={scored_clean[0]["id"]})
        self.assertLess(summary["blind_clean"]["hit_at_1_rate"], 1.0)
        self.assertEqual(code, 1)

    def test_ranking_metrics(self):
        evaluate = importlib.import_module("2_data_search.evaluation.evaluate")
        rows = [
            {"id": "a", "expected": ["제56조"], "rank": 1, "ok": True, "status": "success"},
            {"id": "b", "expected": ["제60조"], "rank": 3, "ok": True, "status": "success"},
            {"id": "c", "expected": ["제46조"], "rank": None, "ok": False, "status": "success"},
            {"id": "d", "expected": [], "rank": None, "ok": True, "status": "empty"},
        ]
        summary = evaluate.summarize(rows)
        self.assertEqual((summary["cases"], summary["scored"]), (4, 3))
        self.assertEqual((summary["hit_at_1"], summary["hit_at_3"]), (1, 2))
        self.assertAlmostEqual(summary["mrr"], round((1 + 1 / 3) / 3, 3))
        self.assertEqual((summary["empty_cases"], summary["empty_correct"]), (1, 1))
        self.assertEqual(summary["by_split"]["all"]["hit_at_1"], 1)

    def _rank_fixtures(self):
        """최저임금법·산재보험법 본문까지 넣은 순위 고정용 픽스처."""
        self.documents[("eflaw", False)] = RANK_LAW_LIST
        self.documents[("eflaw", True)] = {
            "44": RANK_LABOR_BODY, "88": RANK_MINWAGE_BODY, "99": RANK_INJURY_BODY,
            "55": RANK_SEVERANCE_BODY, "77": RANK_FIXED_BODY,
        }

    def test_probation_wage_deduction_ranks_minimum_wage_article_5_first(self):
        self._rank_fixtures()
        result = search.search_law_articles("수습기간에 최저임금을 깎아도 되나요", "2025-12-01")
        self.assertEqual([item["article"] for item in result["sources"]][:2], ["제5조", "제6조"])
        self.assertEqual(result["sources"][0]["law"], "최저임금법")

    def test_immediate_dismissal_ranks_notice_article_26_first(self):
        self._rank_fixtures()
        result = search.search_law_articles("갑자기 오늘부터 나오지 말래요", "2025-12-01")
        self.assertEqual([item["article"] for item in result["sources"]][:2], ["제26조", "제23조"])

    def test_injury_report_ranks_workplace_accident_article_37_first(self):
        self._rank_fixtures()
        result = search.search_law_articles("일하다 다쳤는데 산재 처리를 안 해줘요", "2025-12-01")
        self.assertEqual([item["article"] for item in result["sources"]][:2], ["제37조", "제40조"])

    def test_annual_leave_promotion_ranks_article_61_first(self):
        self._rank_fixtures()
        result = search.search_law_articles("연차 촉진 메일을 받았어요", "2025-12-01")
        self.assertEqual([item["article"] for item in result["sources"]][:2], ["제61조", "제60조"])

    def test_probation_90_percent_ranks_minimum_wage_article_5_first(self):
        self._rank_fixtures()
        result = search.search_law_articles("수습기간에 90%만 줘요", "2025-12-01")
        self.assertEqual(result["sources"][0]["law"], "최저임금법")
        self.assertEqual([item["article"] for item in result["sources"]][:2], ["제5조", "제6조"])

    def test_holiday_work_with_particle_ranks_holiday_article_55_first(self):
        self._rank_fixtures()
        result = search.search_law_articles("공휴일에 출근했어요", "2025-12-01")
        self.assertEqual([item["article"] for item in result["sources"]][:2], ["제55조", "제56조"])

    def test_alias_matching_ignores_one_particle(self):
        retrieval = importlib.import_module("2_data_search.workplace_retrieval")
        question = "공휴일에 출근했어요"
        self.assertTrue(retrieval._matches_alias("공휴일출근", terms.compact(question), question))
        other = "주휴수당을 못 받았어요"
        self.assertFalse(retrieval._matches_alias("공휴일출근", terms.compact(other), other))

    def test_two_letter_alias_boundary_rejects_particle_prefix(self):
        """두 글자 별칭은 앞 글자가 조사·어미면 별개 단어로 보고 매칭하지 않는다."""
        retrieval = importlib.import_module("2_data_search.workplace_retrieval")
        self.assertIn("상계", {alias for document in retrieval._documents()
                               for alias in document["aliases"]})
        # '이상계속'의 '상계'는 '이상'과 '계속'이 붙어 생긴 글자다.
        attached = "1년 이상계속 일했어요"
        self.assertFalse(retrieval._short_alias_matches("상계", attached.casefold()))
        self.assertFalse(retrieval._matches_alias("상계", terms.compact(attached),
                                                  attached.casefold()))
        # 띄어 쓴 독립 단어는 앞 글자가 조사여도 그대로 잡는다.
        spaced = "받은 돈을 상계 처리했어요"
        self.assertTrue(retrieval._matches_alias("상계", terms.compact(spaced), spaced.casefold()))
        self.assertTrue(retrieval._short_alias_matches("상계", "상계는 안 됩니다".casefold()))
        self.assertNotIn("wage-offset", {match["source_id"] for match in
                                          retrieval.retrieve_workplace_context("1년 이상계속 근무했어요")["matches"]})
        self.assertIn("wage-offset", {match["source_id"] for match in
                                       retrieval.retrieve_workplace_context("상계 처리를 했어요")["matches"]})

    def test_structural_signals_catch_paraphrases_without_exact_aliases(self):
        """구조 신호는 문구를 저장하지 않고 서로 다른 낱말의 결합으로 조문을 찾는다."""
        cases = {
            "일주일에 몇 시간까지 일을 시킬 수 있나요": (terms.LABOR, "제53조"),
            "저녁 10시가 넘도록 일했어요": (terms.LABOR, "제56조"),
            "한주를 꽉 채워 나갔어요": (terms.LABOR, "제55조"),
            "10년 전 임금을 지금 청구할 수 있나요": (terms.LABOR, "제49조"),
            "동료가 욕설을 해서 회사에 조사를 요구했어요": (terms.LABOR, "제76조의2"),
            "다친 곳을 다시 수술해야 해요": (terms.INJURY, "제51조"),
            "산정 내역을 서면으로 달라고 했어요": (terms.LABOR, "제48조"),
            "퇴사한 지 2주가 지났는데 월급이 안 들어왔어요": (terms.LABOR, "제36조"),
            "그만둔 지 보름이 지났는데 급여를 못 받았어요": (terms.LABOR, "제36조"),
            "해고를 문자로만 통보받았는데 서면이어야 하나요": (terms.LABOR, "제27조"),
            "즉시 해고 통보를 받으면 30일치 임금을 받을 수 있나요": (terms.LABOR, "제26조"),
            "산재로 다쳐서 쉬는 동안 생활비가 나오나요": (terms.INJURY, "제52조"),
            "회사 사정으로 휴업했는데 그동안 월급을 받을 수 있나요": (terms.LABOR, "제46조"),
            "법에서 정한 하루 노동시간은 몇 시간인가요": (terms.LABOR, "제50조"),
        }
        for question, expected in cases.items():
            with self.subTest(question=question):
                self.assertIn(expected, terms.structural_articles(question))

    def test_structural_hits_count_independent_blind_cases(self):
        """평가 출력은 독립 블라인드에 구조 신호가 몇 건 걸리는지 따로 센다."""
        evaluate = importlib.import_module("2_data_search.evaluation.evaluate")
        cases = evaluate.load_blind_cases(evaluate.INDEPENDENT_PATH)
        hits = evaluate.structural_hits(cases)
        self.assertIn(("independent-blind-5", f"{terms.LABOR} 제53조"), hits)
        summary = evaluate.structural_summary(cases)
        self.assertTrue(summary.startswith(f"구조 신호 {len(hits)}건"))

    def test_structural_signals_do_not_fire_on_adjacent_concepts(self):
        """비슷하지만 다른 조문이 답인 질문에는 구조 신호가 끼어들지 않는다."""
        self.assertNotIn((terms.LABOR, "제76조의2"), terms.structural_articles(
            "직장 내 괴롭힘을 신고했는데 불이익을 받았어요"))
        self.assertNotIn((terms.INJURY, "제51조"), terms.structural_articles(
            "산재 요양 중인데 생활비가 나오나요"))
        self.assertNotIn((terms.LABOR, "제36조"), terms.structural_articles(
            "그만두면 위약금을 내라고 해요"))
        self.assertNotIn((terms.LABOR, "제56조"), terms.structural_articles(
            "저녁 7시까지 일했어요"))
        self.assertNotIn((terms.LABOR, "제27조"), terms.structural_articles(
            "해고를 통보받았는데 이유를 안 알려줘요"))
        self.assertNotIn((terms.LABOR, "제26조"), terms.structural_articles(
            "해고되면 실업급여를 받을 수 있나요"))
        self.assertNotIn((terms.INJURY, "제52조"), terms.structural_articles(
            "산재로 다친 뒤 병원 치료비를 받을 수 있나요"))
        self.assertNotIn((terms.LABOR, "제46조"), terms.structural_articles(
            "회사 사정으로 그만두라고 해서 퇴직했어요"))
        self.assertNotIn((terms.LABOR, "제50조"), terms.structural_articles(
            "하루 8시간 일하는데 쉬는 시간이 없어요"))

    def test_severance_due_within_14_days_ranks_article_9_first(self):
        self._rank_fixtures()
        result = search.search_law_articles("퇴직금을 14일 안에 못 받았어요", "2025-12-01")
        self.assertEqual(result["sources"][0]["law"], "근로자퇴직급여 보장법")
        self.assertEqual([item["article"] for item in result["sources"]][:2], ["제9조", "제8조"])

    def test_bullying_report_retaliation_ranks_article_76_3_first(self):
        self._rank_fixtures()
        result = search.search_law_articles("직장 내 괴롭힘을 신고했는데 불이익을 받았어요", "2025-12-01")
        self.assertEqual([item["article"] for item in result["sources"]][:2], ["제76조의3", "제76조의2"])

    def test_company_case_handling_ranks_article_79_first(self):
        self._rank_fixtures()
        result = search.search_law_articles("산재로 다쳤는데 회사가 공상으로 처리하래요", "2025-12-01")
        self.assertEqual([item["article"] for item in result["sources"]][:2], ["제79조", "제78조"])

    def test_worktime_exemption_ranks_article_63_first(self):
        self._rank_fixtures()
        result = search.search_law_articles("경비원인데 감시단속적 근로라서 근로시간 적용을 빼달래요", "2025-12-01")
        self.assertEqual(result["sources"][0]["article"], "제63조")

    def test_wage_claim_prescription_ranks_article_49_first(self):
        self._rank_fixtures()
        result = search.search_law_articles("3년 전에 못 받은 월급도 지금 받을 수 있나요", "2025-12-01")
        self.assertEqual(result["sources"][0]["law"], "근로기준법")
        self.assertEqual(result["sources"][0]["article"], "제49조")

    def test_monthly_payment_frequency_ranks_article_43_first(self):
        self._rank_fixtures()
        result = search.search_law_articles("월급을 두 달에 한 번씩 줘요", "2025-12-01")
        self.assertEqual(result["sources"][0]["article"], "제43조")

    def test_workplace_violence_ranks_article_8_first(self):
        self._rank_fixtures()
        result = search.search_law_articles("사장이 직원을 때려요", "2025-12-01")
        self.assertEqual(result["sources"][0]["article"], "제8조")

    def test_wage_advance_offset_ranks_article_21_first(self):
        self._rank_fixtures()
        result = search.search_law_articles("월급을 미리 당겨 썼더니 다음 달 월급에서 다 깎았어요", "2025-12-01")
        self.assertEqual(result["sources"][0]["article"], "제21조")

    def test_additional_pay_is_not_wage_advance_and_spelled_night_time_maps_to_article_56(self):
        self._rank_fixtures()
        for elapsed in ("밤 열한 시", "밤 열 한 시", "밤 열두 시"):
            with self.subTest(elapsed=elapsed):
                issue = f"상시근로자 일곱 명인 회사에서 {elapsed}까지 근무했는데 추가 지급이 없었어요."
                self.assertNotIn("전차금 상계의 금지", {topic.legal for topic in terms.matched_topics(issue)})
                result = search.search_law_articles(issue, "2025-12-01")
                self.assertEqual(result["sources"][0]["article"], "제56조")
                self.assertNotIn("제21조", {item["article"] for item in result["sources"]})
        advance = search.search_law_articles("가지급을 받고 다음 달 급여에서 공제됐어요", "2025-12-01")
        self.assertEqual(advance["sources"][0]["article"], "제21조")
        self.assertEqual(search.issue_links._highlights("가지급과 추가 지급", ["가지급"]),
                         [{"start": 0, "end": 3, "text": "가지급"}])

    def test_job_placement_fee_ranks_article_9_first(self):
        self._rank_fixtures()
        result = search.search_law_articles("알바 소개비를 달라고 해요", "2025-12-01")
        self.assertEqual(result["sources"][0]["article"], "제9조")

    def test_contract_document_retention_ranks_article_42_first(self):
        self._rank_fixtures()
        result = search.search_law_articles("계약서 보관 기간은 몇 년인가요", "2025-12-01")
        self.assertEqual(result["sources"][0]["article"], "제42조")

    def test_prenatal_check_time_ranks_article_74_2_first(self):
        self._rank_fixtures()
        result = search.search_law_articles("태아 검진받으러 가는 시간도 근로시간인가요", "2025-12-01")
        self.assertEqual(result["sources"][0]["article"], "제74조의2")

    def test_injury_re_treatment_ranks_article_51_first(self):
        self._rank_fixtures()
        result = search.search_law_articles("산재 재요양 신청을 하려는데요", "2025-12-01")
        self.assertEqual(result["sources"][0]["law"], "산업재해보상보험법")
        self.assertEqual(result["sources"][0]["article"], "제51조")

    def test_precedent_search_reports_out_of_scope_without_lookup(self):
        result = fetch.search_precedents("이혼 합의금은 얼마인가요")
        self.assertEqual(result["status"], "empty")
        self.assertEqual(result["data"]["out_of_scope"]["reason"], "question")
        self.assertFalse(self.requests)

    def test_fixed_term_two_year_limit_ranks_article_4_first(self):
        self._rank_fixtures()
        result = search.search_law_articles("기간제로 2년 넘게 일했는데 계속 계약을 연장해요", "2025-12-01")
        self.assertEqual(result["sources"][0]["law"], "기간제 및 단시간근로자 보호 등에 관한 법률")
        self.assertEqual([item["article"] for item in result["sources"]][:2], ["제4조", "제5조"])

    def test_part_time_overtime_request_ranks_article_6_first(self):
        self._rank_fixtures()
        result = search.search_law_articles("단시간인데 초과근로를 강요해요", "2025-12-01")
        self.assertEqual(result["sources"][0]["law"], "기간제 및 단시간근로자 보호 등에 관한 법률")
        self.assertEqual(result["sources"][0]["article"], "제6조")

    def test_particle_tolerant_matching_skips_unrelated_questions(self):
        retrieval = importlib.import_module("2_data_search.workplace_retrieval")
        for question in ("오늘 날씨가 좋네요", "점심 메뉴를 골랐어요", "대출 이자를 갚았어요",
                         "90%만 할인해요", "공휴일에는 문을 닫아요", "연차 보고서를 제출했어요"):
            with self.subTest(question=question):
                self.assertEqual(retrieval.retrieve_workplace_context(question)["matches"], [])


if __name__ == "__main__":
    unittest.main()
