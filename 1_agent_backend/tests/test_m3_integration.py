"""M1 upload IDs and M3 masked document facts across the API boundary."""
from __future__ import annotations

import importlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import pytest

from fastapi.testclient import TestClient

from dev.app import app

graph = importlib.import_module("1_agent_backend.agent.graph")
file_store = importlib.import_module("1_agent_backend.api.file_store")
tools_module = importlib.import_module("1_agent_backend.agent.tools")
FIXTURE = Path(__file__).resolve().parents[2] / "3_analytics" / "tests" / "fixtures" / "contract.pdf"
LAW_SOURCE = {"law": "근로기준법", "article": "제56조", "summary": "테스트 근거",
              "url": "https://www.law.go.kr/법령/근로기준법/제56조",
              "effective_date": "2026-10-08", "verified": "verified"}


@pytest.mark.parametrize('review,expected', [
    ({'template_profile':'part_time','template_selection_requires_confirmation':False,
      'template_candidates':[{'id':'part_time','title':'단시간근로자 표준근로계약서'}]},'part_time'),
    ({'template_profile':'part_time','template_selection_requires_confirmation':True,
      'template_candidates':[{'id':'part_time','title':'단시간근로자 표준근로계약서'}]},None),
    ({'template_profile':'part_time','template_candidates':[{'id':'part_time'}]},None),
    ({'template_profile':'general','template_selection_requires_confirmation':False,
      'template_candidates':[{'id':'part_time'},{'id':'fixed_term'}]},None),
    ({'template_profile':'part_time','template_selection_requires_confirmation':False,
      'template_candidates':[{'id':'fixed_term'}]},None),
    ({'template_profile':'part_time','template_selection_requires_confirmation':False,
      'template_candidates':[]},None),
    ({},None), (None,None), ('invalid review',None),
])
def test_document_template_search_uses_question_and_only_confirmed_type(tmp_path,review,expected):
    path=tmp_path/'document.pdf'
    search=Mock(return_value={'status':'empty','data':{},'sources':[], 'missing_inputs':[],'error':None})
    data={'masked':True,'facts':[{'field':'hourly_wage','value':'12000','raw_text':'시급 12000원','page':1}],
          'contract_review':review}
    extract=Mock(return_value={'status':'success','data':data,'sources':[], 'missing_inputs':[],'error':None})
    response={'documents':[],'missing_inputs':[],'summary_items':[]}
    with patch.object(graph,'resolve_file',return_value=path):
        documents=graph._extract_documents({'question':'급여는 언제 지급되나요?','file_ids':['doc']},
            {'extract_document_facts':extract,'search_standard_templates':search},{},response)
    search.assert_called_once_with(query='급여는 언제 지급되나요?',template_id=expected,limit=5)
    assert documents['doc'].data['facts']==data['facts']
    assert response['documents'][0]['template_search']==search.return_value
    graph.contracts.ToolResponse.model_validate(response['documents'][0]['template_search'])


def test_cached_document_search_is_rerun_for_each_question(tmp_path):
    path=tmp_path/'document.pdf'
    cached={'status':'success','data':{'masked':True,'facts':[]},'sources':[], 'missing_inputs':[],'error':None}
    extract=Mock(side_effect=AssertionError('cached extraction should be reused'))
    search=Mock(return_value={'status':'empty','data':{},'sources':[], 'missing_inputs':[],'error':None})
    with patch.object(graph,'resolve_file',return_value=path), patch.object(graph,'load_extraction',return_value=cached):
        for question in ('임금 지급일이 언제인가요?','휴게시간은 언제인가요?'):
            graph._extract_documents({'question':question,'file_ids':['doc']},
                {'extract_document_facts':extract,'search_standard_templates':search},{},
                {'documents':[],'missing_inputs':[],'summary_items':[]},cache_enabled=True)
    assert [call.kwargs['query'] for call in search.call_args_list]==['임금 지급일이 언제인가요?','휴게시간은 언제인가요?']
    assert all(call.kwargs['template_id'] is None for call in search.call_args_list)
    extract.assert_not_called()


@pytest.mark.parametrize('unconfirmed', [True,False])
def test_question_reaches_real_m3_template_search_with_optional_filter(tmp_path,unconfirmed):
    tools=tools_module.get_registered_tools()
    tools['extract_document_facts']=lambda **kwargs:{'status':'success','sources':[],
        'missing_inputs':[],'error':None,'data':{'masked':True,'facts':[], 'contract_review':{
            'template_profile':'part_time','template_selection_requires_confirmation':unconfirmed,
            'template_candidates':[{'id':'part_time','title':'단시간근로자 표준근로계약서'}]}}}
    with patch.object(graph,'resolve_file',return_value=tmp_path/'document.pdf'):
        for question,term in [('월급 언제 받나요','임금'),('일하는 장소가 어디예요','근무장소')]:
            response={'documents':[],'missing_inputs':[],'summary_items':[]}
            graph._extract_documents({'question':question,'file_ids':['doc']},tools,{},response)
            result=response['documents'][0]['template_search']
            graph.contracts.ToolResponse.model_validate(result)
            assert result['status']=='success'
            assert result['data']['template_filter']==(None if unconfirmed else 'part_time')
            assert term in result['data']['matches'][0]['matched_terms']
            if not unconfirmed:
                assert all(hit['template_id']=='part_time' for hit in result['data']['matches'])


@pytest.mark.parametrize('failure', ['exception','invalid_response','tool_error','unregistered'])
def test_template_search_failure_keeps_extracted_facts(tmp_path,failure,caplog):
    data={'masked':True,'facts':[{'field':'hourly_wage','value':'12000','raw_text':'시급 12000원','page':1}]}
    tools={'extract_document_facts':lambda **kwargs:{'status':'success','data':data,'sources':[], 'missing_inputs':[],'error':None}}
    if failure=='exception':tools['search_standard_templates']=Mock(side_effect=RuntimeError('PRIVATE SEARCH FAILURE'))
    elif failure=='invalid_response':tools['search_standard_templates']=Mock(return_value={'status':'bad'})
    elif failure=='tool_error':tools['search_standard_templates']=Mock(return_value={
        'status':'error','data':{},'sources':[],'missing_inputs':[],'error':'검색 자료 검증 실패'})
    response={'documents':[],'missing_inputs':[],'summary_items':[]}
    with patch.object(graph,'resolve_file',return_value=tmp_path/'doc.pdf'):
        documents=graph._extract_documents({'question':'임금','file_ids':['doc']},tools,{},response)
    assert documents['doc'].data['facts']==data['facts']
    assert response['documents'][0]['facts']==data['facts']
    assert response['documents'][0]['template_search']['status']=='error'
    assert '참고 서식 검색 확인' in response['missing_inputs']
    assert 'PRIVATE SEARCH FAILURE' not in caplog.text+str(response)


def law_response(**kwargs):
    return {"status": "success", "data": {"reference_date": "2026-12-07",
            "analytics_plan": {"calculations": [{"calc_type": "overtime"}]}},
            "sources": [LAW_SOURCE], "missing_inputs": [], "error": None}


class M3IntegrationTests(unittest.TestCase):
    def test_upload_and_analyze_use_opaque_id_and_masked_facts(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"M1_UPLOAD_DIR": folder}):
            with FIXTURE.open("rb") as source:
                upload = TestClient(app).post("/v1/files", files={"file": ("contract.pdf", source, "application/pdf")})
            self.assertEqual(upload.status_code, 200)
            info = upload.json()
            self.assertEqual(info["status"], "success")
            self.assertTrue(info["masked"])
            self.assertEqual(info["kind"], "contract")
            self.assertIsNotNone(file_store.resolve_file(info["file_id"]))
            tools = tools_module.get_registered_tools()
            tools["search_law_articles"] = lambda **kwargs: {
                "status": "empty", "data": {}, "sources": [], "missing_inputs": [], "error": None,
            }
            result = graph.run_agent({
                "question": "계약서 검토", "reference_date": "2026-12-07", "file_ids": [info["file_id"]],
            }, tools)
            self.assertEqual(result["status"], "partial")
            self.assertTrue(result["summary_items"][0]["source_highlights"])
            self.assertIn("문서 개인정보 마스킹 수동 확인", result["missing_inputs"])
            self.assertFalse(result["calculations"])

    def test_path_like_file_id_is_rejected(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"M1_UPLOAD_DIR": folder}):
            self.assertIsNone(file_store.resolve_file("../contract.pdf"))

    def test_confirmed_document_fact_reaches_m3_calculation_with_provenance(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, {"M1_UPLOAD_DIR": folder}):
            file_id = "a" * 32
            (Path(folder) / f"{file_id}.pdf").write_bytes(FIXTURE.read_bytes())
            tools = tools_module.get_registered_tools()
            tools["search_law_articles"] = law_response
            request = {"question": "연장근로수당", "reference_date": "2026-12-07",
                       "file_ids": [file_id], "confirmed_inputs": {
                           "ordinary_monthly_basis_hours": 200,
                           "overtime_hours": 10,
                           "base_salary_is_monthly_ordinary_wage": True,
                           "ordinary_wage_confirmed": True,
                           "applicability_confirmed": True,
                           "article_56_applies": True,
                           "daytime_overtime_only": True,
                           "confirmed_fact_fields": ["monthly_salary"],
                       }}
            pending = graph.run_agent(request, tools)
            self.assertFalse(pending["calculations"])
            self.assertIn("문서 수치 원본·개인정보 확인", pending["missing_inputs"])
            request["confirmed_inputs"].update(
                document_review_confirmed=True, privacy_review_confirmed=True,
            )
            untrusted = graph.run_agent(request, tools)
            self.assertFalse(untrusted["calculations"])
            self.assertIn("승인된 검토 기록 필요", untrusted["missing_inputs"])
            request["review_id"] = "approved"
            with patch.object(graph, "valid_review", return_value=True):
                result = graph.run_agent(request, tools)
            self.assertEqual(result["calculations"][0]["expected_amount"], 187500)
            self.assertEqual(result["calculations"][0]["document_evidence"][0]["field"], "monthly_salary")
            self.assertEqual(result["calculations"][0]["law_refs"][0]["article"], "제56조")
            self.assertTrue(result["calculations"][0]["formula"])
            self.assertTrue(result["documents"][0]["contract_review"])

    def test_spoofed_law_result_cannot_authorize_calculation(self):
        tools = tools_module.get_registered_tools()
        tools["search_law_articles"] = lambda **kwargs: {
            **law_response(), "sources": [],
        }
        result = graph.run_agent({"question": "연장근로수당", "reference_date": "2026-12-07",
                                  "confirmed_inputs": {"ordinary_hourly_wage": 10000,
                                  "overtime_hours": 10, "ordinary_wage_confirmed": True,
                                  "applicability_confirmed": True, "article_56_applies": True,
                                  "daytime_overtime_only": True,
                                  "law_result": law_response()}}, tools)
        self.assertFalse(result["calculations"])
        self.assertTrue(any("law_result.sources" in item for item in result["missing_inputs"]))

    def test_all_m3_calculation_types_use_m2_verified_source(self):
        cases = [
            ("minwage", "최저임금법", "제6조", 2156880, {
                "included_wage": 2000000, "minimum_wage_basis_hours": 209,
                "minimum_wage_rate_confirmed": True, "included_wage_scope_confirmed": True,
                "minimum_wage_hours_confirmed": True, "single_rate_period_confirmed": True,
            }),
            ("annual", "근로기준법", "제60조", 280000, {
                "unused_days": "3.5", "daily_leave_wage": 80000,
                "unused_leave_payable_confirmed": True, "daily_wage_basis_confirmed": True,
            }),
            ("employer_injury_compensation", "근로기준법", "제79조", 240000, {
                "average_daily_wage": 100000, "paid_daily_wage": 20000,
                "compensation_days": 5, "article_79_applies": True,
                "average_wage_confirmed": True, "no_duplicate_compensation_confirmed": True,
                "compensation_days_confirmed": True,
            }),
        ]
        for kind, law_name, article, expected, values in cases:
            with self.subTest(calc_type=kind):
                source = {**LAW_SOURCE, "law": law_name, "article": article}
                tools = tools_module.get_registered_tools()
                tools["search_law_articles"] = lambda **kwargs: {
                    "status": "success", "data": {"reference_date": "2026-12-07",
                    "analytics_plan": {"calculations": [{"calc_type": kind, "m3_status": "pending"}]}},
                    "sources": [source], "missing_inputs": [], "error": None,
                }
                with patch.object(graph, "valid_review", return_value=True):
                    result = graph.run_agent({"question": kind, "reference_date": "2026-12-07",
                        "confirmed_inputs": {"applicability_confirmed": True, **values},
                        "review_id": "approved"}, tools)
                self.assertEqual(result["calculations"][0]["expected_amount"], expected)

    def test_sickness_insurance_plan_is_not_employer_compensation(self):
        tools = tools_module.get_registered_tools()
        tools["search_law_articles"] = lambda **kwargs: {
            "status": "success", "data": {"reference_date": "2026-12-07",
            "analytics_plan": {"calculations": [{"calc_type": "injury"}]}},
            "sources": [{**LAW_SOURCE, "law": "산업재해보상보험법", "article": "제52조"}],
            "missing_inputs": [], "error": None,
        }
        result = graph.run_agent({"question": "산재 휴업급여", "reference_date": "2026-12-07",
            "confirmed_inputs": {"applicability_confirmed": True}}, tools)
        self.assertFalse(result["calculations"])
        self.assertIn("산재보험 휴업급여 계산은 현재 지원하지 않습니다", result["missing_inputs"])


if __name__ == "__main__":
    unittest.main()
