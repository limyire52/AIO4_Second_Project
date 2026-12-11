"""Deterministic consultation decisions across turns."""
from __future__ import annotations

from importlib import import_module

consult = import_module("1_agent_backend.agent.consultation")
store = import_module("1_agent_backend.agent.case_store")
state = import_module("1_agent_backend.agent.state")
workflow = import_module("1_agent_backend.agent.workflow")


def _understand(text, case=None, skill="dismissal"):
    case = case or store.new_case()
    return consult.understand_case(consult.masked_text(text), case, {"skill": skill})


def test_case_question_priority_and_confirmed_fact_not_reasked():
    case = store.new_case()
    case = consult.merge_facts(case, _understand("해고 통보를 받았어요", case))
    slots = consult.clarification_slots(case, _understand("해고 통보를 받았어요", case))
    assert len(slots) == 2
    assert slots[0][0] == "regular_employee_count"
    case = consult.merge_facts(case, _understand("직원 7명입니다", case))
    assert case.facts["regular_employee_count"].status == "confirmed"
    assert "regular_employee_count" not in [slot for slot, _ in consult.clarification_slots(case, _understand("해고 통보를 받았어요", case))]


def test_short_answer_attaches_pending_question_and_uncertainty():
    case = store.new_case()
    case.pending_question = state.PendingQuestion(slot="tenure_months", text="근속 기간은?", asked_turn=1)
    case = consult.merge_facts(case, _understand("8개월이요", case))
    assert case.facts["tenure_months"].value == 8
    assert case.facts["tenure_months"].status == "confirmed"
    assert case.pending_question is None

    case.pending_question = state.PendingQuestion(slot="regular_employee_count", text="상시 근로자는?", asked_turn=2)
    case = consult.merge_facts(case, _understand("7명 정도", case))
    assert case.facts["regular_employee_count"].value == 7
    assert case.facts["regular_employee_count"].status == "uncertain"


def test_unknown_answer_stops_reasking():
    case = store.new_case()
    case.active_issues = ["unfair_dismissal"]
    case.pending_question = state.PendingQuestion(slot="regular_employee_count", text="상시 근로자는?", asked_turn=1)
    case = consult.merge_facts(case, _understand("모르겠어요", case))
    assert case.facts["regular_employee_count"].value is None
    assert case.pending_question is None
    assert "regular_employee_count" not in [slot for slot, _ in consult.clarification_slots(case, _understand("해고 통보를 받았어요", case))]


def test_conflict_waits_for_confirmation_and_correction_invalidates_evidence():
    case = store.new_case()
    case.facts["regular_employee_count"] = state.Fact(value=7, source="user", turn=1, status="confirmed")
    case.legal_evidence_ids = ["law-1"]
    case = consult.merge_facts(case, _understand("직원 8명입니다", case))
    assert case.facts["regular_employee_count"].value == 7
    assert case.conflicts == ["regular_employee_count"]
    assert case.pending_question is not None
    case.turn = 2
    case = consult.merge_facts(case, _understand("8명이 맞아요", case))
    assert case.facts["regular_employee_count"].value == 8
    assert case.facts["regular_employee_count"].source == "user_correction"
    assert case.conflicts == []
    assert case.legal_evidence_ids == []


def test_new_topic_isolates_prior_facts_but_keeps_role():
    case = store.new_case()
    case.turn = 2
    case.user_role = "worker"
    case.facts["regular_employee_count"] = state.Fact(value=7, source="user", turn=1, status="confirmed")
    next_case = consult.merge_facts(case, _understand("새 상담: 연차가 궁금합니다", case, "annual_leave"))
    assert next_case.case_id != case.case_id
    assert next_case.thread_id != case.thread_id
    assert next_case.facts == {}
    assert next_case.user_role == "worker"


def test_concept_question_has_no_clarification():
    case = store.new_case()
    understood = _understand("연차휴가란 무엇인가요?", case, "annual_leave")
    case = consult.merge_facts(case, understood)
    assert consult.clarification_slots(case, understood) == []
    dismissal = _understand("해고란 무엇인가요?", case, "dismissal")
    case = consult.merge_facts(case, dismissal)
    assert consult.clarification_slots(case, dismissal) == []


def test_graph_short_reply_does_not_repeat_slot(tmp_path, monkeypatch):
    monkeypatch.setenv("M1_CASE_DB", str(tmp_path / "cases.sqlite3"))
    tools = {"search_law_articles": lambda **kwargs: {
        "status": "empty", "data": {}, "sources": [], "missing_inputs": [], "error": None,
    }}
    first = workflow.run_workflow({"question": "해고 통보를 받았어요", "reference_date": "2026-12-08"}, tools)
    assert len(first["followup_questions"]) <= 2
    assert any("상시" in text for text in first["followup_questions"])
    second = workflow.run_workflow({"question": "7명 정도", "reference_date": "2026-12-08",
                                    "case_id": first["case_id"], "thread_id": first["thread_id"]}, tools)
    saved = store.SQLiteCaseRepository().load(first["thread_id"])
    assert saved.facts["regular_employee_count"].status == "uncertain"
    assert not any("상시" in text for text in second["followup_questions"])
    assert len(second["followup_questions"]) <= 2


def test_legacy_followup_session_masks_free_text(tmp_path, monkeypatch):
    monkeypatch.setenv("M1_SESSION_DIR", str(tmp_path / "sessions"))
    sessions = import_module("1_agent_backend.api.session_store")
    session_id = sessions.create_session({"question": "연락처 010-1234-5678로 전화해 주세요",
                                          "additional_note": "메일 test@example.com"}, [])
    saved = sessions.load_session(session_id)["request"]
    assert "010-1234-5678" not in str(saved)
    assert "test@example.com" not in str(saved)
