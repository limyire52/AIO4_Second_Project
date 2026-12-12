"""The opt-in contract branch must leave established routes intact."""
from importlib import import_module
from types import SimpleNamespace
import pytest

review = import_module("1_agent_backend.agent.contract_review")
workflow = import_module("1_agent_backend.agent.workflow")


def document():
    present = ("contract_period", "workplace", "job_description", "work_hours", "break_time",
               "annual_leave", "payment_method", "document_delivery", "holidays", "wage_amount")
    items = [{"field": field, "status": "present", "evidence": [{"page": 1, "raw_text": field}]}
             for field in present]
    return SimpleNamespace(status="success", data={"kind": "contract", "facts": [
        {"field": "contract_period", "value": "2026-01-01~2026-12-31"},
        {"field": "monthly_salary", "value": "200000"}],
        "masked_pages": ["근로계약서\n근로개시일 2026-01-01\n대표자 성명: 주식회사 새봄\n"
                         "휴일: 토요일과 일요일 모두 주휴일\n상여금 100,000원\n"
                         "매월 정기 수당 650,000원\n사회보험 적용여부\n계약서 교부"],
        "contract_review": {"items": items}})


def test_review_finds_salary_and_contract_issues():
    result = review.evaluate({"file1": document()}, "2026-12-11")
    indexed = {(item["level"], item["item"]): item for item in result["issues"]}
    assert "850,000원" in indexed[("위반 소지", "임금")]["reason"]
    assert ("보완 필요", "휴일") in indexed
    assert ("보완 필요", "서명란") in indexed
    assert ("확인 필요", "상여금") in indexed
    assert {"근로개시일", "근무장소", "업무", "소정근로시간", "휴게시간", "연차", "사회보험", "교부"} <= set(result["ok_items"])


def test_flag_and_specific_question_keep_existing_route(monkeypatch):
    state = {"question_purpose": "계약서 보고 항목 확인해줘", "documents": {"f": document()},
             "question_focus": {"skill": "contract"}}
    assert workflow._route_contract_review(state) == "contract_review"
    assert workflow._route_contract_review({**state, "question_focus": {"skill": "weekly_holiday"}}) == "decide"
    monkeypatch.setenv("CONTRACT_REVIEW_ENABLED", "false")
    assert workflow._route_contract_review(state) == "decide"


def test_generic_item_request_on_single_contract_uses_review_route():
    state = {"question_purpose": "이거 보고 항목 확인해줘", "documents": {"f": document()},
             "question_focus": {}}
    assert workflow._route_contract_review(state) == "contract_review"
    assert workflow._route_contract_review({**state, "question_purpose": "이거보고 확인해줘"}) == "contract_review"
    assert workflow._route_contract_review({**state, "question_purpose": "이거 보고 확인해줘"}) == "contract_review"
    assert workflow._route_contract_review({**state, "question_purpose": "연장근로 항목 확인해줘",
                                            "question_focus": {"skill": "overtime"}}) == "decide"
    assert workflow._route_contract_review({**state, "documents": {"f": document(), "other": document()}}) == "decide"


@pytest.mark.parametrize("question", ["계약서 보고 항목 확인해줘", "이거 보고 항목 확인해줘",
                                      "이거보고 확인해줘"])
def test_graph_returns_review_without_changing_existing_fields(monkeypatch, tmp_path, question):
    graph = import_module("1_agent_backend.agent.graph")
    monkeypatch.setenv("M1_CASE_DB", str(tmp_path / "cases.sqlite3"))
    monkeypatch.setattr(graph, "_extract_documents", lambda *args, **kwargs: {"f": document()})
    monkeypatch.setattr(workflow, "_route_contract_review", workflow._route_contract_review)
    tools = {"search_law_articles": lambda **kwargs: {"status": "empty", "data": {},
              "sources": [], "missing_inputs": [], "error": None}}
    result = workflow.run_workflow({"question": question, "file_ids": ["f"],
                                    "reference_date": "2026-12-11"}, registered_tools=tools)
    assert result["status"] == "completed"
    assert result["contract_review"]["issues"]
    assert "answer" in result and "summary_items" in result and "matched_issues" in result
