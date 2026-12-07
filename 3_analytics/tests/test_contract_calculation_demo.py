"""사용자가 실행하는 샘플 연결 시연의 저장 파일·추출 근거까지 확인한다."""
import json

from test_extract import ROOT, load, assert_contract

demo = load(ROOT / "3_analytics/samples/run_contract_calculation.py", "test_contract_calculation_demo")


def test_pdf_to_calculation_demo_and_replay(tmp_path, monkeypatch):
    monkeypatch.setattr(demo, "OUTPUT", tmp_path)
    report = demo.run()
    assert report["test_only"] is True and report["m2_api_called"] is False
    assert report["extracted"] == {"monthly_salary":"2500000", "unit":"원/월", "page":2}
    assert report["success"]["expected_amount"] == 179426
    assert report["missing"]["amount_generated"] is False
    calculate = demo.load("calc.py", "test_demo_replay_calc").calculate_labor
    for case in ("success", "missing"):
        inputs = json.loads((tmp_path/f"inputs_{case}.demo.json").read_text(encoding="utf-8"))
        stored = json.loads((tmp_path/f"result_{case}.demo.json").read_text(encoding="utf-8"))
        assert_contract(stored)
        assert calculate("overtime", inputs) == stored
        assert "base_salary" not in inputs  # 월급을 입력에 복사해 우회하지 않고 실제 facts에서 연결한다.
        assert stored["data"]["document_evidence"][0]["field"] == "monthly_salary"
    text = "\n".join(p.read_text(encoding="utf-8") for p in tmp_path.glob("*.json"))
    assert "900101-1234567" not in text and "박가상" not in text
