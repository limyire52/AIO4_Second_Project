from importlib import import_module

extractor = import_module("3_analytics.payslip_v2.extractor")
checks = import_module("1_agent_backend.agent.payslip_checks")
workflow = import_module("1_agent_backend.agent.workflow")
branch = import_module("1_agent_backend.agent.payslip_review_v2")
contracts = import_module("1_agent_backend.schemas.contracts")


def sample():
    return {"kind": "payslip", "masked_pages": ["""임금명세서
성명: [성명]
지급일: 2025-07-25
귀속연월: 2025-07
기본급 | 2,750,000 | 소득세 | 52,530
연장근로수당 | 90,270 | 국민연금 | 22,950
야간근로수당 | 105,315 | 고용보험 | 4,590
휴일근로수당 | 0 | 건강보험 | 90,390
가족수당 | 0 | 장기요양 | 11,700
식대(비과세) | 200,000 | 지방소득세 | 5,250
지급액계 | 3,145,585 | 공제액계 | 187,410
실지급액: 2,958,175
연장근로수당 산출식: 10030 x 1.5 x 연장근로시간
야간근로수당 산출식: 10030 x 1.5 x 야간근로시간"""]}


def test_two_column_totals_and_zero_values():
    data = extractor.extract_payslip(sample())
    assert data["추출신뢰도"] == "high"
    assert data["불일치합계"] == [] and data["반복항목"] == []
    assert next(item for item in data["지급"] if item["항목"] == "휴일근로수당")["금액"] == 0
    assert next(item for item in data["공제"] if item["항목"] == "건강보험")["금액"] == 90390
    assert next(item for item in data["지급"] if item["항목"] == "식대")["비과세"]
    assert data["산출식"][0]["근로시간"] is None
    assert round(data["산출식"][0]["역산근로시간"]) == 6


def test_deterministic_checks():
    data = extractor.extract_payslip(sample())
    rows = checks.run_checks(data)
    assert any(row["구분"] == "위반" and row["항목"] == "통상시급" and "13,158" in row["기준값"] for row in rows)
    assert any(row["구분"] == "위반" and "실제 근로시간" in row["항목"] for row in rows)
    assert any(row["항목"] == "연장근로수당" and row["차액"] > 0 for row in rows)
    assert {"최저임금", "식대 비과세", "합계 계산"} <= {row["항목"] for row in rows if row["구분"] == "적정"}
    assert 60000 <= sum(row["차액"] or 0 for row in rows if row["항목"] in
                        {"연장근로수당", "야간근로수당"}) <= 62000
    assert 79000 <= checks.premium_shortage_with_meal(data) <= 80500
    assert any(row["항목"] == "국민연금" and "132,550" in row["기준값"] for row in rows)
    assert any(row["항목"] == "고용보험" and "26,510" in row["기준값"] for row in rows)


def test_flag_and_fallback_preserve_old_route(monkeypatch):
    document = contracts.ToolResponse(status="success", data=sample())
    state = {"question_purpose": "임금명세서 확인해줘", "documents": {"f": document},
             "payload": {"reference_date": "2025-07-31"}, "response": {"status": "failed", "answer": ""},
             "tools": {}}
    assert workflow._route_payslip_review(state) == "payslip_review_v2"
    reviewed = workflow._payslip_review_v2(state)
    assert reviewed["payslip_v2_ok"] and reviewed["response"]["payslip_review_v2"]["rows"]
    monkeypatch.setenv("PAYSLIP_REVIEW_V2", "false")
    assert workflow._route_payslip_review(state) == "case_understand"
    monkeypatch.setenv("PAYSLIP_REVIEW_V2", "true")
    monkeypatch.setattr(branch, "review", lambda state: 1/0)
    assert workflow._payslip_review_v2(state)["payslip_v2_ok"] is False


def test_generic_followup_uses_latest_request_and_keeps_readable_items():
    source = sample()
    source["masked_pages"][0] = source["masked_pages"][0].replace("공제액계 | 187,410", "공제액계 | 180,000")
    document = contracts.ToolResponse(status="success", data=source)
    state = {"question_purpose": "연장근로가 맞나요?", "payload": {"_latest_answer": "이거 보고 항목 확인해줘",
             "reference_date": "2025-07-31"}, "documents": {"f": document},
             "response": {"status": "failed", "answer": ""}, "tools": {}}
    assert workflow._route_payslip_review(state) == "payslip_review_v2"
    result = workflow._payslip_review_v2(state)["response"]["payslip_review_v2"]
    assert result["items"]["지급"] and result["items"]["공제"]
    assert result["warning"] and "지급" in result["headline"]
    assert all(row["구분"] != "위반" for row in result["rows"])


def test_itemized_request_uses_summary_without_legal_review():
    document = contracts.ToolResponse(status="success", data=sample())
    state = {"question_purpose": "급여 명세서를 항목별로 표로 정리해줘", "documents": {"f": document},
             "payload": {"reference_date": "2025-07-31"}, "response": {"status": "failed", "answer": ""},
             "tools": {}}
    assert workflow._route_payslip_review(state) == "payslip_review_v2"
    result = workflow._payslip_review_v2(state)["response"]["payslip_review_v2"]
    assert result["summary_only"] and not result["rows"]
    assert result["items"]["지급"] and result["items"]["공제"]
    assert result["items"]["실지급액"] == 2958175
    state["question_purpose"] = "급여 명세서를 항목별로 정리하고 검토해줘"
    assert workflow._payslip_review_v2(state)["response"]["payslip_review_v2"]["rows"]


def test_low_confidence_and_numeric_hours():
    source = sample()
    source["masked_pages"][0] = source["masked_pages"][0].replace("공제액계 | 187,410", "공제액계 | 180,000")
    assert extractor.extract_payslip(source)["추출신뢰도"] == "low"
    source = sample()
    source["masked_pages"][0] = source["masked_pages"][0].replace("x 연장근로시간", "x 6시간")
    assert extractor.extract_payslip(source)["산출식"][0]["근로시간"] == 6


def test_shifted_columns_and_true_repeat_after_validation():
    source = sample()
    source["masked_pages"][0] = source["masked_pages"][0].replace(
        "기본급 | 2,750,000 | 소득세 | 52,530", "기본급 | 소득세 | 2,750,000 | 52,530")
    shifted = extractor.extract_payslip(source)
    assert shifted["추출신뢰도"] == "high" and shifted["열재매칭"]
    assert next(row for row in shifted["공제"] if row["항목"] == "소득세")["금액"] == 52530
    source = sample()
    source["masked_pages"][0] = source["masked_pages"][0].replace(
        "가족수당 | 0 | 장기요양 | 11,700", "가족수당 | 0 | 장기요양 | 11,700\n가족수당 | 0")
    repeated = extractor.extract_payslip(source)
    assert repeated["추출신뢰도"] == "high" and repeated["반복항목"] == ["가족수당"]


def test_ocr_row_keeps_left_payment_and_right_deduction_separate():
    words = [("휴일근로수당", 10), ("0", 150), ("건강보험", 300), ("90,390", 430)]
    source = {"kind": "payslip", "masked_pages": ["임금명세서"],
              "source_locations": [{"ocr_tokens": [{"text": word, "bbox": [x, 12, x+80, 30]}
                                                   for word, x in words]}]}
    result = extractor.extract_payslip(source)
    assert result["지급"][0]["항목"] == "휴일근로수당" and result["지급"][0]["금액"] == 0
    assert result["공제"][0]["항목"] == "건강보험" and result["공제"][0]["금액"] == 90390


def test_real_ocr_corner_boxes_without_token_text_do_not_fall_back():
    lines = ["임금명세서", "기본급", "2,000,000", "소득세", "100,000",
             "휴일근로수당", "건강보험", "50,000", "지급액계", "2,000,000",
             "공제액계", "150,000", "실지급액", "1,850,000"]
    positions = [(0, 0), (0, 30), (150, 31), (300, 30), (450, 31),
                 (0, 60), (300, 61), (450, 61), (0, 90), (150, 90),
                 (300, 91), (450, 91), (0, 120), (150, 121)]
    tokens = [{"id": index, "box": [[x, y], [x+30, y], [x+30, y+15], [x, y+15]]}
              for index, (x, y) in enumerate(positions)]
    document = contracts.ToolResponse(status="success", data={
        "kind": "payslip", "masked_pages": ["\n".join(lines)],
        "source_locations": [{"page": 1, "ocr_tokens": tokens}]})
    state = {"question_purpose": "이거 보고 항목 확인해줘", "documents": {"f": document},
             "payload": {"reference_date": "2025-07-31"}, "response": {"status": "failed", "answer": ""},
             "tools": {}}
    result = workflow._payslip_review_v2(state)
    assert result["payslip_v2_ok"]
    items = result["response"]["payslip_review_v2"]["items"]
    assert items["실지급액"] == 1850000
    assert {item["항목"]: item["금액"] for item in items["지급"]}["휴일근로수당"] == 0
    assert {item["항목"]: item["금액"] for item in items["공제"]}["건강보험"] == 50000


def test_small_workplace_and_2026_rate():
    source = sample()
    source["masked_pages"][0] = source["masked_pages"][0].replace("2025-07", "2026-07")
    data = extractor.extract_payslip(source)
    assert any(row["항목"] == "최저임금" and "10,320" in row["기준값"] for row in checks.run_checks(data))
    assert not any(row["구분"] == "위반" and row["항목"] == "연장근로수당"
                   for row in checks.run_checks(data, "5인 미만"))


def test_graph_payslip_only_and_flag_off(monkeypatch, tmp_path):
    graph = import_module("1_agent_backend.agent.graph")
    document = contracts.ToolResponse(status="success", data=sample())
    monkeypatch.setenv("M1_CASE_DB", str(tmp_path / "case.sqlite3"))
    monkeypatch.setattr(graph, "_extract_documents", lambda *args, **kwargs: {"f": document})
    tools = {"search_law_articles": lambda **kwargs: {"status": "empty", "data": {},
             "sources": [], "missing_inputs": [], "error": None}}
    payload = {"question": "임금명세서 검토해줘", "file_ids": ["f"], "reference_date": "2025-07-31"}
    result = workflow.run_workflow(payload, registered_tools=tools)
    assert result["payslip_review_v2"]["rows"] and result["status"] == "completed"
    organized = workflow.run_workflow({**payload, "question": "급여명세서를 항목별로 표로 정리해줘"},
                                      registered_tools=tools)
    assert organized["payslip_review_v2"]["summary_only"]
    assert organized["payslip_review_v2"]["items"]["지급"]
    followup = workflow.run_workflow({**payload, "question": "연장근로가 맞나요?",
                                      "_latest_answer": "이거 보고 항목 확인해줘"}, registered_tools=tools)
    assert followup["payslip_review_v2"]["items"]["지급"]
    monkeypatch.setenv("PAYSLIP_REVIEW_V2", "false")
    old = workflow.run_workflow(payload, registered_tools=tools)
    assert "payslip_review_v2" not in old
    assert "payslip_review_v2" not in contracts.AnalyzeResponse.model_validate(old).model_dump(mode="json")
