"""가상 샘플 PDF → 실제 추출 Tool → 실제 계산 Tool의 로컬 연결 시연.

법령 응답·법적 적용 확인은 테스트 대역이다. 제품 Agent가 import하지 않는다.
"""
import importlib.util
import json
import sys
from copy import deepcopy
from pathlib import Path

SAMPLES = Path(__file__).resolve().parent
OUTPUT = SAMPLES / "results" / "contract_calculation"


def load(filename, name):
    spec = importlib.util.spec_from_file_location(name, SAMPLES.parent / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def build_cases():
    extraction = load("extract.py", "m3_demo_extract").extract_document_facts(
        "demo_privacy_contract", str(SAMPLES / "privacy_contract.pdf"))
    if extraction["status"] != "success":
        raise RuntimeError("샘플 PDF 추출에 실패했습니다. 설치와 샘플 파일을 확인하세요.")
    salary = [f for f in extraction["data"]["facts"] if f["field"] == "monthly_salary"]
    if len(salary) != 1 or salary[0]["value"] != "2500000" or salary[0]["unit"] != "원/월":
        raise RuntimeError("샘플 월급 추출 결과가 예상과 다릅니다. 저장 전에 원본을 확인하세요.")
    success = {
        "demo_only": True,
        "reference_date": "2026-12-07",
        "document_result": extraction,
        "confirmed_fact_fields": ["monthly_salary"],
        "ordinary_monthly_basis_hours": 209,
        "overtime_hours": 10,
        "applicability_confirmed": True,
        "ordinary_wage_confirmed": True,
        "base_salary_is_monthly_ordinary_wage": True,
        "article_56_applies": True,
        "daytime_overtime_only": True,
        "law_result": {
            "status": "success",
            "data": {"reference_date": "2026-12-07", "test_only": True},
            "sources": [{
                "law": "근로기준법", "article": "제56조", "verified": "verified",
                "effective_date": "2026-10-08",
                "url": "https://www.law.go.kr/법령/근로기준법/제56조",
                "summary": "[테스트 대역] M2 호출 없음. verified와 적용 조건은 계산 경로 검증을 위한 가정.",
            }],
            "missing_inputs": [], "error": None,
        },
    }
    missing = deepcopy(success)
    del missing["ordinary_monthly_basis_hours"]
    del missing["overtime_hours"]
    return extraction, {"success": success, "missing": missing}


def run():
    extraction, cases = build_cases()
    calculate = load("calc.py", "m3_demo_calc").calculate_labor
    results = {key: calculate("overtime", value) for key, value in cases.items()}
    normal, missing = results["success"], results["missing"]
    if normal["status"] != "success" or normal["data"].get("expected_amount") != 179426:
        raise RuntimeError("정상 계산 결과가 손계산 예상액 179426원과 다릅니다.")
    expected_missing = {"ordinary_monthly_basis_hours", "overtime_hours"}
    if missing["status"] != "missing_input" or set(missing["missing_inputs"]) != expected_missing:
        raise RuntimeError("정보 부족 분기가 예상한 두 항목을 반환하지 않았습니다.")
    if "expected_amount" in missing["data"]:
        raise RuntimeError("정보 부족인데 계산 금액이 생성되었습니다.")
    report = {
        "test_only": True, "m2_api_called": False,
        "description": "실제 샘플 PDF 추출·계산 Tool 연결. 법령 조회·법적 적용은 테스트 대역.",
        "extracted": {"monthly_salary": "2500000", "unit": "원/월", "page": normal["data"]["document_evidence"][0]["page"]},
        "test_supplements": {"ordinary_monthly_basis_hours": 209, "overtime_hours": 10,
                             "note": "두 수치는 PDF 추출값이 아니라 테스트용 보완값. 통상임금·법령 적용 확인도 테스트 가정."},
        "success": {"status": normal["status"], "expected_amount": normal["data"]["expected_amount"],
                    "hand_formula": "2500000 / 209 * 10 * 1.5 → 원 단위 반올림 179426"},
        "missing": {"status": missing["status"], "missing_inputs": missing["missing_inputs"], "amount_generated": False},
    }
    OUTPUT.mkdir(parents=True, exist_ok=True)
    files = {"extraction.demo.json": extraction, "report.demo.json": report}
    for key in cases:
        files[f"inputs_{key}.demo.json"] = cases[key]
        files[f"result_{key}.demo.json"] = results[key]
    for name, content in files.items():
        (OUTPUT / name).write_text(json.dumps(content, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return report


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    try:
        report = run()
    except (OSError, RuntimeError) as exc:
        print(f"샘플 연결 검증 실패: {exc}", file=sys.stderr)
        return 1
    print("[테스트 전용] 법령 응답·적용 조건은 대역이며 M2 API를 호출하지 않습니다.")
    print(f"정상 계산: PASS | {report['success']['status']} | {report['success']['expected_amount']:,}원")
    print("정보 부족: PASS | missing_input | 월 산정 기준시간·연장시간 필요 | 금액 미생성")
    print(f"결과 폴더: {OUTPUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
