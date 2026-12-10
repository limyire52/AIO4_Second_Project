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
    assert "work_hours" in facts[0]["concept_ids"]
    assert "overtime_work" not in facts[0]["concept_ids"]
    assert "base_salary" in facts[1]["concept_ids"]
    assert "ordinary_wage" not in facts[1]["concept_ids"]
    assert facts[2]["concept_ids"] == ["bonus"] and facts[2]["needs_review"]
    items = mapping.map_statement_details({"line_items": [{"name": "보너스",
        "canonical_name": "상여금", "alias_requires_confirmation": True}]})
    assert items[0]["name"] == "보너스"
    assert items[0]["concept_ids"] == ["bonus"]
    assert items[0]["alias_requires_confirmation"] is True


def test_m3_table_contract_article_and_field_reach_one_issue():
    mapping = import_module("1_agent_backend.agent.term_mapping")
    matcher = import_module("1_agent_backend.agent.matched_results")
    ref = {"law": "근로기준법", "article": "제17조", "verified": "verified",
           "url": "https://www.law.go.kr/법령/근로기준법/제17조"}
    issue = {"issue_id": 1, "label": "근로조건 명시", "law_refs": [ref]}
    facts = mapping.map_document_facts([
        {"field": "work_hours", "raw_text": "소정근로시간 09:00~18:00", "page": 2},
        {"field": "bonus", "raw_text": "보너스 20만원", "page": 2, "needs_review": True},
    ])
    assert "contract_terms" in mapping.map_law_issue(issue)
    assert "contract_terms" in facts[0]["concept_ids"]
    result = matcher.match_results([issue], [], [{"file_id": "contract", "kind": "contract",
        "masked": True, "facts": facts}], [], "근로계약서 확인")
    assert [(fact["field"], fact["page"]) for fact in result[0]["document_evidence"]] == [("work_hours", 2)]
    assert "bonus" not in [fact["field"] for fact in result[0]["document_evidence"]]
    other = matcher.match_results([issue], [], [{"file_id": "payslip", "kind": "payslip",
        "masked": True, "facts": facts}], [], "근로계약서 확인")
    assert other[0]["document_evidence"] == []


def test_m3_table_aliases_keep_review_without_legal_reclassification():
    mapping = import_module("1_agent_backend.agent.term_mapping")
    facts = mapping.map_document_facts([
        {"field": "overtime_pay", "raw_text": "잔업대 20만원", "needs_review": True},
        {"field": "break_time", "raw_text": "점심시간 12:00~13:00", "needs_review": True},
        {"field": "hourly_wage", "raw_text": "시간당 임금 1만원", "needs_review": True},
    ])
    assert "overtime_work" in facts[0]["concept_ids"]
    assert "break_time" in facts[1]["concept_ids"]
    assert "hourly_wage" in facts[2]["concept_ids"]
    assert "ordinary_wage" not in facts[2]["concept_ids"]
    assert all(fact["needs_review"] for fact in facts)


def test_m3_statement_amount_and_date_keep_source_location():
    mapping = import_module("1_agent_backend.agent.term_mapping")
    items = mapping.map_statement_details({
        "critical_amounts": {"gross_pay": [{"value": "2200000", "page": 1,
                                            "raw_text": "지급총액 2,200,000원"}]},
        "dates": {"payment_date": [{"value": "2026-12-09", "page": 2,
                                    "raw_text": "지급일 2026-12-09"}]},
    })
    assert [(item["field"], item["page"]) for item in items] == [("gross_pay", 1), ("payment_date", 2)]
    assert all("wage_statement" in item["concept_ids"] for item in items)
    matcher = import_module("1_agent_backend.agent.matched_results")
    ref = {"law": "근로기준법", "article": "제48조", "verified": "verified",
           "url": "https://www.law.go.kr/법령/근로기준법/제48조"}
    result = matcher.match_results([{"issue_id": 1, "label": "임금명세서", "law_refs": [ref]}], [],
        [{"file_id": "pay", "kind": "payslip", "masked": True, "facts": [],
          "mapped_statement_items": items}], [], "급여명세서 확인")
    assert [(fact["field"], fact["page"]) for fact in result[0]["document_evidence"]] == [
        ("gross_pay", 1), ("payment_date", 2)]
