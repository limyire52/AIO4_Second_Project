"""가상 샘플 2개만 검증하고 마스킹된 전체 텍스트와 분석 JSON을 저장한다."""
import importlib.util
import json
from pathlib import Path

SAMPLES = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("m3_sample_extract", SAMPLES.parent / "extract.py")
extract = importlib.util.module_from_spec(spec)
spec.loader.exec_module(extract)

CASES = {
    "privacy_contract": {
        "kind": "contract",
        "private": ["박가상", "김샘플", "900101-1234567", "010-0000-0000",
                    "contract.worker@example.com", "000000000001", "가상시 테스트구 샘플로 101"],
        "preserved": ["250만원", "2,500,000원", "09:00~18:00", "12:00~13:00", "2026-01-01~2026-12-31"],
        "facts": {"monthly_salary": "2500000", "base_salary": "2500000", "work_hours": "09:00~18:00",
                  "break_time": "12:00~13:00", "contract_period": "2026-01-01~2026-12-31"},
    },
    "privacy_payslip": {
        "kind": "payslip",
        "private": ["이샘플", "920202-2345678", "010-0000-0001", "payslip.worker@example.com",
                    "000-000000-00002", "가상시 테스트구 명세로 202"],
        "preserved": ["2026-11", "2,500,000원", "150,000원", "50,000원", "100,000원", "250,000원", "2,550,000원"],
        "facts": {"base_salary": "2500000", "overtime_pay": "150000", "night_pay": "50000",
                  "holiday_pay": "100000", "deductions": "250000", "net_pay": "2550000", "payment_period": "2026-11"},
    },
}


def main():
    results = SAMPLES / "results"
    results.mkdir(exist_ok=True)
    for stem, case in CASES.items():
        pdf = SAMPLES / (stem + ".pdf")
        texts, methods, failures = extract._read_pages(pdf)
        assert not failures, "PDF/OCR 읽기 실패"
        original = "\n".join(texts)
        masked_pages = extract._mask_pages(texts)
        masked = "\n\n".join(f"[{i}쪽]\n{text}" for i, text in enumerate(masked_pages, 1))
        for token in case["private"]:
            assert token in original, "샘플 개인정보를 원문에서 읽지 못했습니다."
            assert token not in masked, "샘플 개인정보 마스킹에 실패했습니다."
        for token in case["preserved"]:
            assert token in masked, "임금·시간·기간 값이 변경되었습니다."
        result = extract.extract_document_facts("sample_" + stem, str(pdf))
        assert result["status"] == "success", result["error"]
        assert result["data"]["kind"] == case["kind"]
        actual = {fact["field"]: fact["value"] for fact in result["data"]["facts"]}
        assert actual == case["facts"], "추출값이 기대 결과와 다릅니다."
        serialized = json.dumps(result, ensure_ascii=False, indent=2)
        assert all(token not in serialized for token in case["private"])
        assert all(f["page"] == 2 for f in result["data"]["facts"])
        (results / (stem + "_masked.txt")).write_text(masked, encoding="utf-8")
        (results / (stem + "_analysis.json")).write_text(serialized, encoding="utf-8")
        print(f"{stem}: PASS | {len(case['private'])} private values masked | {len(actual)} facts preserved")
    print("Saved masked text and analysis JSON to 3_analytics/samples/results/")


if __name__ == "__main__":
    main()
