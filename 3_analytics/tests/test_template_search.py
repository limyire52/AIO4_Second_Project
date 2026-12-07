"""검색 관련성·출처 추적·공통 Tool 계약·실패 경계를 확인한다."""
import json

import pytest

from test_extract import ROOT, load, assert_contract

search = load(ROOT / "3_analytics/template_search.py", "test_m3_template_search")


@pytest.mark.parametrize("query,template,term", [
    ("알바 근로일별 근무시간은 어떻게 적나요", "part_time", "근로시간"),
    ("급여 지급일과 지급 방법", "fixed_term", "지급방법"),
    ("부모 동의서가 궁금해요", "guardian_consent", "친권자"),
    ("쉬는 시간", "construction_daily", "휴게"),
    ("보너스", "indefinite", "상여금"),
])
def test_relevance_and_provenance(query, template, term):
    result = search.search_standard_templates(query, template, 3)
    assert_contract(result)
    assert result["status"] == "success"
    assert result["sources"] == []  # sources는 법령 전용. 서식은 data.references.
    assert result["data"]["references"][0]["reference_kind"] == "template"
    for hit in result["data"]["matches"]:
        assert hit["template_id"] == template
        assert hit["page"] is None and hit["legal_rule"] is False
        assert hit["source_url"].startswith("https://www.moel.go.kr/")
        assert term in search._compact(hit["text"])
    assert result["data"]["generation_performed"] is False


def test_returned_text_is_exact_corpus_text_and_order_is_deterministic():
    result = search.search_standard_templates("연차 휴가", limit=4)
    assert result == search.search_standard_templates("연차 휴가", limit=4)
    corpus = {c["chunk_id"]:c for c in [json.loads(line) for line in
              (search.REFERENCE/"template_chunks.jsonl").read_text(encoding="utf-8").splitlines()]}
    assert len(result["data"]["matches"]) == 4
    for hit in result["data"]["matches"]:
        original = corpus[hit["chunk_id"]]
        assert {k:hit[k] for k in original} == original


def test_work_hours_retrieves_actual_part_time_schedule():
    result = search.search_standard_templates("근무시간", "part_time",10)
    assert any("4. 근로일 및 근로일별 근로시간" in hit["text"] for hit in result["data"]["matches"])


def test_no_match_is_empty():
    result = search.search_standard_templates("우주선 연료 분사장치")
    assert_contract(result)
    assert result["status"] == "empty"
    assert result["data"]["matches"] == [] and result["data"]["references"] == []


@pytest.mark.parametrize("query", ["", "  ", "?!"])
def test_blank_query_needs_input(query):
    result = search.search_standard_templates(query)
    assert result["status"] == "missing_input" and result["missing_inputs"] == ["query"]


@pytest.mark.parametrize("query,template,limit", [(None,None,5),("임금",None,True),("임금",None,0),
    ("임금",None,11),("임금",[],5),("x"*2001,None,5),("임금","unknown",5)])
def test_invalid_input(query, template, limit):
    result = search.search_standard_templates(query, template, limit)
    assert_contract(result)
    assert result["status"] == "error"


def test_missing_corpus_is_error_not_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(search,"REFERENCE",tmp_path)
    assert search.search_standard_templates("임금")["status"] == "error"


def test_changed_corpus_is_rejected(tmp_path, monkeypatch):
    for name in ("contract_forms_catalog.json", "general_contract_moel_2025.hwp",
                 "contract_forms_moel_2025.txt", "template_chunks.jsonl"):
        (tmp_path/name).write_bytes((search.REFERENCE/name).read_bytes())
    with (tmp_path/"template_chunks.jsonl").open("ab") as stream:
        stream.write(b"\n")
    monkeypatch.setattr(search,"REFERENCE",tmp_path)
    assert search.search_standard_templates("임금")["status"] == "error"
