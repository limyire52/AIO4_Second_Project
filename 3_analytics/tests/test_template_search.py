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


def test_section_context_is_bound_to_the_chunk_range_and_not_model_fields():
    _,forms,chunks=search._load_corpus()
    for chunk in chunks:
        sections=[s for s in forms[chunk.template_id]['sections']
                  if chunk.paragraph_start<=s['paragraph']<=chunk.paragraph_end]
        assert chunk._section_number==', '.join(str(s['number']) for s in sections)
        assert chunk._section_title=='; '.join(s['title'] for s in sections)
        assert 'section_title' not in chunk.model_dump()
        assert '_section_title' not in chunk.model_dump()
    consent=next(c for c in chunks if c.template_id=='guardian_consent')
    assert consent._section_number==consent._section_title==''
    opening=next(c for c in chunks if c.template_id=='indefinite' and c.paragraph_start==1)
    assert opening._section_title==''  # 다음 절의 제목을 거슬러 상속하지 않는다.
    assert search.Chunk.model_config['extra']=='forbid'
    with pytest.raises(search.ValidationError):
        search.Chunk.model_validate(dict(**opening.model_dump(),section_title='임금'))


@pytest.mark.parametrize('title,query,term', [('임  금','월급','임금'),
                                         ('근 무 장 소','일하는 장소','근무장소')])
def test_section_title_affects_both_bm25_and_topic_gate_without_changing_text(title,query,term):
    chunk=search._load_corpus()[2][0].model_copy(deep=True)
    chunk.text='기재란'
    assert search._rank(query,[chunk])==[]
    chunk._section_number='2'
    chunk._section_title=title
    ranked=search._rank(query,[chunk])
    assert len(ranked)==1 and ranked[0][0]>0 and term in ranked[0][2]
    assert chunk.text=='기재란'
    # 주제 확장이 없는 질문도 제목의 글자 2개 조각을 점수에 사용한다.
    chunk._section_title='특별검색표지'
    assert search._rank('특별검색표지',[chunk])[0][0]>0


def test_form_title_is_not_used_as_search_text():
    chunk=search._load_corpus()[2][0].model_copy(deep=True)
    chunk.text='기재란'
    chunk.title='임금 근무장소 표준근로계약서'
    assert search._rank('임금',[chunk])==[]
    assert search._rank('근무장소',[chunk])==[]
    assert search._rank('근로계약서',[chunk])==[]


def test_public_section_metadata_preserves_all_original_fields_and_warnings():
    result=search.search_standard_templates('임금',limit=3)
    assert_contract(result)
    originals={c.chunk_id:c.model_dump() for c in search._load_corpus()[2]}
    for hit in result['data']['matches']:
        assert {key:hit[key] for key in originals[hit['chunk_id']]}==originals[hit['chunk_id']]
        assert hit['section_number'] and search._compact(hit['section_title'])=='임금'
    assert result['data']['retrieval_method']=='local_bm25_character_bigrams_with_aliases'
    assert result['data']['legal_judgment_performed'] is False
    assert result['data']['warnings']==[
        '서식 검색 점수는 정확도·법적 적용 확률이 아닙니다.',
        '검색된 참고 서식은 법령이 아닙니다. 법령 매칭·계산 대상 결정·검증은 담당 Agent에서 수행합니다.',
        '검색 미발견은 문서의 누락·법적 의무 부재를 의미하지 않습니다.']


@pytest.mark.parametrize('query,expected',[
    ('월급 언제 받나요','임금'),('점심시간은 휴게시간인가요','휴게'),
    ('연차는 며칠인가요','연차유급휴가'),('4대보험 가입했나요','사회보험'),
    ('계약서를 받았나요','근로계약서교부'),('일하는 장소가 어디예요','근무장소'),
    ('미성년자 동의서','친권자'),('초과근무 수당','초과근로'),
    ('계약기간이 언제까지인가요','근로계약기간'),('임금','임금'),
])
def test_requested_questions_keep_relevant_top_hit(query,expected):
    result=search.search_standard_templates(query,limit=3)
    assert result['status']=='success'
    assert expected in result['data']['matches'][0]['matched_terms']
