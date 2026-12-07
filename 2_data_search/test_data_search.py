"""팀 Tool 계약, XML 파싱 및 예외 처리의 네트워크 없는 검증."""
from __future__ import annotations

import importlib
import os
import unittest
from datetime import date
from unittest.mock import patch
from urllib.error import URLError
from urllib.parse import parse_qs, urlencode, urlsplit

drf = importlib.import_module("2_data_search.law_api")
terms = importlib.import_module("2_data_search.labor_terms")
search = importlib.import_module("2_data_search.search")
fetch = importlib.import_module("2_data_search.fetch")
p4 = importlib.import_module("2_data_search.p4_server")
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
        return FakeHTTPResponse(self.documents[params["target"], "lawService" in url.path])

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

    def test_overtime_handoff_requires_confirmed_assumptions(self):
        inputs = {
            "base_salary": 2_090_000,
            "overtime_hours": 10,
            "employee_count": 5,
            "ordinary_monthly_basis_hours": 209,
            "base_salary_is_monthly_ordinary_wage": True,
            "article_56_applies": True,
            "daytime_overtime_only": True,
        }
        handoff = analytics.prepare_overtime_inputs(inputs)
        self.assertEqual(handoff["m3_kwargs"], {"calc_type": "overtime", "inputs": {
            "base_salary": 2_090_000, "overtime_hours": 10,
        }})
        inputs.update(ordinary_monthly_basis_hours=174, article_56_applies=None)
        handoff = analytics.prepare_overtime_inputs(inputs)
        self.assertIsNone(handoff["m3_kwargs"])
        self.assertEqual(handoff["missing_inputs"], ["article_56_applies"])
        self.assertEqual(handoff["unsupported_inputs"], ["ordinary_monthly_basis_hours"])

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

    def test_p4_routes_forward_the_korean_query_and_keep_tool_contract(self):
        from urllib.parse import urlencode

        query = "근로기준법 제56조"
        self.documents["moelCgmExpc", True] = "<CgmExpc><관련법령>근로기준법 제56조</관련법령></CgmExpc>"
        params = urlencode({"q": query, "reference_date": "2025-12-01"})
        status, law = p4.dispatch("/v1/laws/search", params)
        self.assertEqual((status, law["status"]), (200, "success"))
        self.assertEqual(law["data"]["articles"][0]["article"], "제56조")
        status, cases = p4.dispatch("/v1/precedents", urlencode({"q": query, "limit": 1}))
        self.assertEqual((status, cases["status"]), (200, "success"))
        self.assertEqual(len(cases["data"]["precedents"]), 1)
        self.assertEqual(len(cases["data"]["administrative_cases"]), 1)
        self.assertEqual(p4.dispatch("/.env", "")[0], 404)
        self.assertEqual(p4.dispatch("/v1/precedents", "limit=abc")[0], 400)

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
        _, result = p4.dispatch("/v1/precedents", urlencode({
            "q": "근로기준법 제56조도 궁금하고 회사에서 태움을 당했어요",
        }))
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


if __name__ == "__main__":
    unittest.main()
