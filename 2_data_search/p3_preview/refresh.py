"""팀 서버 없이 실제 M2 조회 결과로 P3 검증 화면의 스냅샷을 갱신한다."""
from argparse import ArgumentParser
from importlib import import_module
import json
from pathlib import Path
import sys


PAGE = Path(__file__).resolve().with_name("index.html")
QUESTION = "📄 근로기준법 제56조도 궁금하고, 회사에서 태움을 당했어요. 고정ＯＴ도 확인하고 싶어요."
SNAPSHOT_OPEN = '<script type="application/json" id="m2-data">'
EXPECTED = {"근로기준법 제56조": "제56조", "태움": "제76조의2", "고정ＯＴ": "제56조"}


def save_snapshot(question, reference_date, groups):
    view_groups = []
    for group in groups:
        view = {key: group[key] for key in ("issue_id", "kind", "label", "highlights", "clarifications", "case_status")}
        view["law_refs"] = [
            {key: ref[key] for key in ("law", "article", "url")} for ref in group["law_refs"]
        ]
        for category in ("precedents", "administrative_cases"):
            view[category] = [
                {key: case[key] for key in ("case_no", "title", "url")} for case in group[category]
            ]
        view_groups.append(view)
    payload = json.dumps(
        {"question": question, "reference_date": reference_date, "issue_links": view_groups},
        ensure_ascii=False, indent=2,
    ).replace("<", "\\u003c")
    before, marker, rest = PAGE.read_text(encoding="utf-8").partition(SNAPSHOT_OPEN)
    _, closing, after = rest.partition("</script>")
    if not (marker and closing):
        raise SystemExit("검증 페이지에서 데이터를 갱신할 위치를 찾을 수 없습니다.")
    PAGE.write_text(f"{before}{marker}\n{payload}\n{closing}{after}", encoding="utf-8")


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--reference-date", default="2026-12-07", help="법령 조회 기준일(YYYY-MM-DD)")
    args = parser.parse_args()
    sys.path.insert(0, str(PAGE.parents[2]))
    search = import_module("2_data_search.search")
    result = search.search_law_articles(QUESTION, args.reference_date, ["급여·수당", "근로계약"], include_cases=True)
    if result["status"] != "success":
        raise SystemExit(f"M2 조회 실패 ({result['status']}) · 기존 스냅샷 유지")
    groups = result["data"]["issue_links"]
    for expression, article in EXPECTED.items():
        if not any(any(span["text"] == expression for span in group["highlights"])
                   and any(ref["article"] == article for ref in group["law_refs"]) for group in groups):
            raise SystemExit(f"{expression}에 연결된 {article}를 확인할 수 없습니다 · 기존 스냅샷 유지")
    save_snapshot(QUESTION, result["data"]["reference_date"], groups)
    print(f"P3 preview updated: {PAGE}")


if __name__ == "__main__":
    main()
