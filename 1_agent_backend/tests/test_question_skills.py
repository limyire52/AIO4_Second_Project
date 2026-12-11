"""M1 질문 스킬이 M2/M3 Tool을 선택하고 원문 적합성을 따로 검증한다."""
from importlib import import_module

skills = import_module("1_agent_backend.agent.question_skills")
workflow = import_module("1_agent_backend.agent.workflow")
context = import_module("1_agent_backend.agent.document_context")


def test_question_focus_and_elliptical_followup():
    first = skills.choose_skill("김하늘 연장수당 확인해줘")
    second = skills.choose_skill("박서연은?", first)
    assert (first["skill"], first["person"]) == ("overtime", "김하늘")
    assert (second["skill"], second["person"]) == ("overtime", "박서연")
    assert "연장근로수당" in skills.focused_query("박서연은?", second)
    assert skills.choose_skill("계약서의 임금을 확인해줘")["skill"] == "wage"
    assert skills.choose_skill("근로시간은?")["person"] is None


def test_m2_issue_selection_and_m3_alias_confirmation():
    focus = skills.choose_skill("특근대가 맞나요?")
    issues = [{"label": "최저임금"}, {"label": "휴일근로"}]
    assert skills.select_issues(focus, issues) == [issues[1]]
    document = {"facts": [{"raw_text": "특근대 200,000원", "needs_review": True}]}
    questions = skills.ambiguity_questions(focus, [document])
    assert len(questions) == 1 and "원래 근무일인지 휴일인지" in questions[0]
    assert skills.ambiguity_questions(focus, [{"facts": [{**document["facts"][0], "needs_review": False}]}]) == []


def test_amount_needs_same_document_person_period_topic_and_location():
    focus = skills.choose_skill("'정지우' 1주차, 2주차 총임금 계산해줘")
    fact = {"file_id": "file-a", "page": 1, "field": "gross_pay", "raw_text": "정지우 1주차 50만원"}
    assert not skills.scope_verified(focus, [fact])[0]
    assert skills.scope_verified(focus, [fact, {**fact, "page": 2, "raw_text": "정지우 2주차 60만원"}])[0]
    assert not skills.scope_verified(focus, [fact, {**fact, "file_id": "file-b", "raw_text": "정지우 2주차 60만원"}])[0]
    assert not skills.scope_verified(focus, [{**fact, "page": None, "raw_text": "정지우 1주차, 2주차"}])[0]
    assert not skills.scope_verified(focus, [{**fact, "raw_text": "정지우 1주차"},
                                             {**fact, "page": 2, "raw_text": "박서연 2주차"},
                                             {**fact, "page": 3, "raw_text": "정지우 2주차", "field": "break_time"}])[0]


def test_similarity_only_ranks_candidates(monkeypatch):
    import numpy as np

    class Encoder:
        def encode(self, values):
            return np.array([[1., 0.]] if values[0].startswith("query:") else
                            [[1., 0.] if "다른 사람" in value else [0., 1.] for value in values])

    monkeypatch.setattr(context, "import_module", lambda name: type("Semantic", (), {
        "configured_encoder": staticmethod(lambda: Encoder())}) if name.endswith("semantic_retrieval") else None)
    docs = {"file": {"data": {"masked": True, "masked_pages":
            ["다른 사람 2주차 임금"] + ["일반 계약 사항"] * 8}}}
    candidates = context.select_context("정지우 2주차 임금", docs)
    assert candidates[0]["text"] == "다른 사람 2주차 임금"
    assert not skills.scope_verified(skills.choose_skill("정지우 2주차 총임금 계산해줘"), [
        {"file_id": "file", "page": 1, "field": "gross_pay", "raw_text": candidates[0]["text"]}])[0]


def test_agent_calls_reference_tool_and_answers_only_selected_issue():
    source = {"law": "근로기준법", "article": "제56조", "summary": "시험용",
              "url": "https://www.law.go.kr/example", "verified": "verified"}
    searched = []
    tools = {
        "retrieve_workplace_skill": lambda question, reference_date: {
            "status": "success", "data": {"matches": [{"search_terms": ["연장근로"]}]}},
        "search_law_articles": lambda **kwargs: searched.append(kwargs["issue"]) or {
            "status": "success", "data": {"issue_links": [
                {"issue_id": 1, "label": "휴게시간", "law_refs": [source]},
                {"issue_id": 2, "label": "연장근로", "law_refs": [source]}]},
            "sources": [source], "missing_inputs": [], "error": None},
    }
    result = workflow.run_workflow({"question": "연장수당 확인해줘", "reference_date": "2026-12-10"}, tools)
    assert len(result["matched_issues"]) == 1
    assert result["matched_issues"][0]["issue_id"] == 2
    assert "휴게시간" not in result["answer"]
    assert "제56조" not in result["answer"]
    assert result["matched_issues"][0]["law_refs"][0]["article"] == "제56조"
    assert searched and "연장수당" in searched[0]
