"""현장어 스킬 선택과 MCP 보충 조회의 안전한 분기를 검증한다."""
from importlib import import_module

knowledge = import_module("1_agent_backend.agent.external_knowledge")
workflow = import_module("1_agent_backend.agent.workflow")


def test_workplace_skill_uses_local_mapping_only_for_matched_expression():
    found = knowledge.retrieve_workplace_skill("대휴를 받았습니다", "2026-12-10")
    assert found["status"] == "success"
    assert found["data"]["matches"]
    assert knowledge.retrieve_workplace_skill("안녕하세요", "2026-12-10")["status"] == "empty"


def test_understand_records_skill_only_when_it_matches():
    tool = lambda question, date: knowledge.retrieve_workplace_skill(question, date)
    state = {"payload": {"question": "대휴가 무엇인가요?", "reference_date": "2026-12-10"},
             "response": {"missing_inputs": []}, "tools": {"retrieve_workplace_skill": tool},
             "observations": []}
    selected = workflow._understand(state)
    assert selected["skill_context"]["matches"]
    assert selected["observations"] == [{"tool": "retrieve_workplace_skill", "status": "success"}]
    state["payload"]["question"] = "안녕하세요"
    assert workflow._understand(state)["observations"] == []


def test_mcp_is_called_only_with_m2_verified_article_and_keeps_it_supplemental():
    calls = []
    state = {"question_purpose": "대휴 법령 원문 확인", "skill_context": {"matches": [{}]},
             "payload": {"reference_date": "2026-12-10"},
             "response": {"summary_items": [{"law_refs": [
                 {"verified": "verified", "law": "근로기준법", "article": "제56조"}]}]},
             "tools": {"lookup_law_with_mcp": lambda *args: calls.append(args) or {
                 "status": "success", "data": {"provider": "korean-law-mcp"}}},
             "observations": []}
    result = workflow._mcp(state)
    assert calls == [("근로기준법", "제56조", "2026-12-10")]
    assert result["mcp_lookup"]["provider"] == "korean-law-mcp"
    state["response"]["summary_items"][0]["law_refs"][0]["verified"] = "candidate"
    calls.clear()
    assert workflow._mcp(state)["last_action"] == "mcp"
    assert not calls


def test_injected_tools_never_launch_external_mcp():
    state = {"registered_tools": {"lookup_law_with_mcp": lambda *args: 1},
             "question_purpose": "법령 원문", "skill_context": {"matches": [{}]}}
    assert workflow._mcp(state) == {"last_action": "mcp"}


def test_mcp_unavailable_does_not_start_process(monkeypatch):
    monkeypatch.setattr(knowledge, "mcp_available", lambda: False)
    result = knowledge.lookup_law_with_mcp("근로기준법", "제56조", "2026-12-10")
    assert result["status"] == "empty"
    assert result["data"]["reason"] == "mcp_runtime_unavailable"


def test_mcp_protocol_discovers_tool_and_checks_returned_article(monkeypatch):
    events = []

    class Session:
        def request(self, method, params):
            events.append((method, params))
            if method == "tools/list":
                return {"tools": [{"name": "get_law_text", "inputSchema": {
                    "properties": {"lawName": {}, "jo": {}, "efYd": {}},
                    "required": ["lawName", "jo"]}}]}
            if method == "tools/call":
                return {"content": [{"type": "text", "text": "근로기준법 제56조 원문"}]}
            return {}

        def _send(self, value):
            events.append(("notification", value))

        def close(self):
            events.append(("close", {}))

    monkeypatch.setattr(knowledge, "mcp_available", lambda: True)
    monkeypatch.setattr(knowledge, "_StdioMcp", Session)
    result = knowledge.lookup_law_with_mcp("근로기준법", "제56조", "2026-12-10")
    assert result["status"] == "success"
    call = next(params for name, params in events if name == "tools/call")
    assert call["arguments"] == {"lawName": "근로기준법", "jo": "제56조", "efYd": "20261210"}
    assert events[-1][0] == "close"


def test_mcp_stdio_process_round_trip_without_network(tmp_path, monkeypatch):
    server = tmp_path / "fake_mcp.py"
    server.write_text('''import json
import sys
for line in sys.stdin:
    request = json.loads(line)
    if "id" not in request:
        continue
    method = request["method"]
    if method == "tools/list":
        result = {"tools": [{"name": "get_law_text", "inputSchema": {
            "properties": {"lawName": {}, "jo": {}, "efYd": {}},
            "required": ["lawName", "jo"]}}]}
    elif method == "tools/call":
        result = {"content": [{"type": "text", "text": "근로기준법 제56조 본문"}]}
    else:
        result = {"protocolVersion": "2025-06-18"}
    print(json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}), flush=True)
''', encoding="utf-8")
    monkeypatch.setattr(knowledge, "MCP_LAUNCHER", server)
    monkeypatch.setattr(knowledge, "mcp_available", lambda: True)
    result = knowledge.lookup_law_with_mcp("근로기준법", "제56조", "2026-12-10")
    assert result["status"] == "success"
