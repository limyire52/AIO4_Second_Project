"""Actual PDF/DOCX extraction survives unavailable or empty external lookup."""
from importlib import import_module
from pathlib import Path
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

router = import_module('1_agent_backend.api.router')
ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.parametrize('suffix', ['pdf', 'docx'])
@pytest.mark.parametrize('lookup_state', ['empty', 'error', 'exception'])
def test_read_documents_survive_lookup_failure(tmp_path, monkeypatch, suffix, lookup_state):
    for key, folder in [('M1_UPLOAD_DIR', 'uploads'), ('M1_REVIEW_DIR', 'reviews'), ('M1_SESSION_DIR', 'sessions'), ('M3_BASIC_WORK_DIR', 'locks')]:
        monkeypatch.setenv(key, str(tmp_path/folder))
    monkeypatch.delenv('PYTHONPATH', raising=False)
    tools = router.tools_mod.get_registered_tools()
    def lookup(**kwargs):
        if lookup_state == 'exception':
            raise ConnectionError('test-only unavailable service')
        return dict(status=lookup_state, data={'issue_links': []}, sources=[], missing_inputs=[],
                    error='test-only unavailable service' if lookup_state == 'error' else None)
    tools['search_law_articles'] = lookup
    run = router.graph.run_agent
    monkeypatch.setattr(router.graph, 'run_agent', lambda payload, **kwargs: run(payload, registered_tools=tools, **kwargs))
    app = FastAPI()
    app.include_router(router.router)
    client = TestClient(app)
    sample = ROOT/f'3_analytics/samples/privacy_contract.{suffix}'
    upload = client.post('/v1/files', files={'file': (sample.name, sample.read_bytes())}).json()
    assert upload['status'] == 'success', upload
    file_id = upload['file_id']
    request = dict(question='첨부 문서 내용을 확인해 주세요', reference_date='2026-12-10', file_ids=[file_id],
                   file_access_tokens={file_id: upload['access_token']})
    for endpoint in ['/v1/analyze', '/v1/analyze/stream']:
        reply = client.post(endpoint, json=request)
        assert reply.status_code == 200
        result = json.loads(reply.text.splitlines()[-1])['data'] if endpoint.endswith('/stream') else reply.json()
        assert result['status'] == 'partial'
        assert len(result['documents']) == 1
        doc = result['documents'][0]
        assert doc['read_summary']['text_locations'] > 0
        assert doc['read_summary']['fact_count'] == len(doc['facts'])
        assert 'masked_pages' not in doc
        assert '첨부 문서' in result['answer'] and '판독 결과' in result['answer']


def test_missing_law_key_preserves_identified_topics(monkeypatch):
    workflow = import_module('1_agent_backend.agent.workflow')
    tools = router.tools_mod.get_registered_tools()
    search = import_module('2_data_search.search')
    # The real M2 topic planner still runs; only credential lookup is disabled.
    monkeypatch.setattr(search.drf, '_read_oc', lambda: '')
    tools['search_law_articles'] = search.search_law_articles
    result = workflow.run_workflow({'question': '근로계약서의 근로시간과 임금 조건을 확인해 주세요',
                                    'reference_date': '2026-12-10'}, registered_tools=tools)
    assert result['matched_issues']
    assert result['status'] == 'partial'
    assert all(issue['assessment']['status'] == 'needs_review' for issue in result['matched_issues'])
    assert all(not issue['law_refs'] for issue in result['matched_issues'])
    assert any('LAW_API_OC' in value for value in result['missing_inputs'])


@pytest.mark.parametrize('suffix', ['pdf', 'docx'])
def test_verified_law_reconnects_document_evidence(tmp_path, monkeypatch, suffix):
    # Verified source is a test fixture. No external API/LLM is called.
    graph = import_module('1_agent_backend.agent.graph')
    workflow = import_module('1_agent_backend.agent.workflow')
    file_id = 'c'*32
    sample = ROOT/f'3_analytics/samples/privacy_contract.{suffix}'
    monkeypatch.setattr(graph, 'resolve_file', lambda value: sample if value == file_id else None)
    monkeypatch.setenv('M3_BASIC_WORK_DIR', str(tmp_path/'locks'))
    tools = router.tools_mod.get_registered_tools()
    source = dict(law='근로기준법', article='제50조', summary='테스트용 법령 출처',
                  verified='verified', effective_date='2026-01-01',
                  url='https://www.law.go.kr/법령/근로기준법/제50조')
    tools['search_law_articles'] = lambda **kwargs: dict(status='success', sources=[source],
        data={'issue_links': [{'issue_id': 1, 'label': '근로시간', 'law_refs': [source]}]}, missing_inputs=[], error=None)
    result = workflow.run_workflow(dict(question='첨부 계약서의 근로시간 확인', reference_date='2026-12-10',
                                        file_ids=[file_id]), registered_tools=tools)
    assert result['matched_issues'][0]['law_refs']
    assert result['matched_issues'][0]['document_evidence']
    assert any(fact['field'] == 'work_hours' for fact in result['matched_issues'][0]['document_evidence'])
