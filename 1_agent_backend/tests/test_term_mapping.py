from importlib import import_module


def test_m2_law_term_and_m3_field_share_overtime_concept():
    mapping = import_module("1_agent_backend.agent.term_mapping")

    law_concepts = mapping.map_law_issue({"label": "연장근로수당"})
    facts = mapping.map_document_facts([
        {"field": "overtime_pay", "value": 300000, "raw_text": "야근수당"}
    ])

    assert "overtime_work" in law_concepts
    assert "overtime_work" in facts[0]["concept_ids"]
    assert set(law_concepts) & set(facts[0]["concept_ids"])


def test_m1_assemble_adds_shared_concept_to_law_and_document():
    workflow = import_module("1_agent_backend.agent.workflow")
    tools = import_module("1_agent_backend.agent.term_mapping")

    class Law:
        status = "success"
        sources = []
        data = {"issue_links": [{"issue_id": 1, "label": "연장근로수당", "law_refs": []}]}

    response = {
        "issue_links": [], "summary_items": [], "precedents": [],
        "documents": [{"facts": [{"field": "overtime_pay", "value": 300000}]}],
    }
    state = {"law": Law(), "response": response, "tools": {
        "map_law_issue": tools.map_law_issue,
        "map_document_facts": tools.map_document_facts,
    }}

    workflow._assemble(state)

    assert response["issue_links"][0]["concept_ids"] == ["overtime_work"]
    assert response["documents"][0]["facts"][0]["concept_ids"] == ["overtime_work"]
    assert response["matched_concepts"] == ["overtime_work"]


def test_m3_mapping_keeps_legal_distinctions_and_review_flags():
    mapping = import_module("1_agent_backend.agent.term_mapping")
    facts = mapping.map_document_facts([
        {"field": "work_hours", "raw_text": "근무시간 9시~18시"},
        {"field": "base_salary", "raw_text": "기본급 220만원"},
        {"field": "bonus", "raw_text": "보너스 20만원", "needs_review": True},
    ])
    assert facts[0]["concept_ids"] == ["work_hours"]
    assert "overtime_work" not in facts[0]["concept_ids"]
    assert facts[1]["concept_ids"] == ["base_salary"]
    assert "ordinary_wage" not in facts[1]["concept_ids"]
    assert facts[2]["concept_ids"] == ["bonus"] and facts[2]["needs_review"]
    items = mapping.map_statement_details({"line_items": [{"name": "보너스",
        "canonical_name": "상여금", "alias_requires_confirmation": True}]})
    assert items[0]["name"] == "보너스"
    assert items[0]["concept_ids"] == ["bonus"]
    assert items[0]["alias_requires_confirmation"] is True
