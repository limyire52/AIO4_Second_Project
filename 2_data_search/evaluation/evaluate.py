"""M2 검색 품질 비교평가: 튜닝셋(golden)과 고정 블라인드셋(blind)의 조문 순위 적중률·MRR.

`golden_qa.json`은 튜닝에 쓰는 core/holdout이고, `blind_qa.json`은 손대지 않는 고정 문항이다.
블라인드 문항이 바뀌면 `blind_qa.lock`의 지문과 달라져 검증이 실패한다.
`blind_qa_independent.json`은 조합 규칙·튜닝 신호를 피해 새로 쓴 두 번째 세트로, 겹침이
하나라도 생기면 기록이 아니라 실패다.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import unicodedata
from importlib import import_module
from pathlib import Path
from typing import Any

search = import_module("2_data_search.search")
drf = import_module("2_data_search.law_api")
terms = import_module("2_data_search.labor_terms")
retrieval = import_module("2_data_search.workplace_retrieval")
references = import_module("2_data_search.article_references")
scope = import_module("2_data_search.scope_guard")

GOLDEN_PATH = Path(__file__).with_name("golden_qa.json")
BLIND_PATH = Path(__file__).with_name("blind_qa.json")
BLIND_LOCK_PATH = Path(__file__).with_name("blind_qa.lock")
CONTAMINATION_PATH = Path(__file__).with_name("blind_qa.contamination.json")
INDEPENDENT_PATH = Path(__file__).with_name("blind_qa_independent.json")
INDEPENDENT_LOCK_PATH = Path(__file__).with_name("blind_qa_independent.lock")
FRESH_PATH = Path(__file__).with_name("blind_qa_fresh.json")
FRESH_LOCK_PATH = Path(__file__).with_name("blind_qa_fresh.lock")
DOCUMENT_PATH = Path(__file__).with_name("document_qa.json")
_BLIND_FIELDS = ("id", "question", "expect_law", "expect_any",
                 "expect_empty", "expect_out_of_scope")


def load_cases(path: str | Path = GOLDEN_PATH) -> list[dict[str, Any]]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def load_blind_cases(path: str | Path = BLIND_PATH) -> list[dict[str, Any]]:
    """블라인드 문항은 split을 파일에 적지 않고 항상 blind로 채점한다."""
    return [{**case, "split": "blind"} for case in load_cases(path)]


def load_document_cases(path: str | Path = DOCUMENT_PATH) -> list[dict[str, Any]]:
    """계약서 조항·급여명세서 항목은 text를 question으로 옮겨 같은 채점기로 측정한다."""
    return [{**case, "question": case["text"], "split": case.get("split", "holdout")}
            for case in load_cases(path)]


def blind_signature(cases: list[dict[str, Any]]) -> str:
    """문항·기대값 원문의 지문. 튜닝으로 블라인드를 고치면 값이 달라진다."""
    canonical = [{key: case.get(key) for key in _BLIND_FIELDS} for case in cases]
    payload = json.dumps(canonical, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def verify_blind_lock(cases: list[dict[str, Any]],
                      path: str | Path = BLIND_LOCK_PATH) -> list[str]:
    """블라인드 세트가 고정 시점 그대로인지 확인한다."""
    lock = json.loads(Path(path).read_text(encoding="utf-8"))
    problems = []
    if lock.get("cases") != len(cases):
        problems.append(f"블라인드 문항 수가 {lock.get('cases')}건에서 {len(cases)}건으로 바뀌었습니다.")
    if lock.get("sha256") != blind_signature(cases):
        problems.append("블라인드 문항 내용이 고정 시점과 다릅니다.")
    return problems


# 블라인드 문항에 그대로 나와도 되는 일반 법률 용어. 튜닝용 현장어·레코드 검색어와 구분한다.
# 여기에 현장어를 넣으면 검사가 무력해지므로 아래 일반 용어 검사가 함께 돈다.
PLAIN_LEGAL_TERMS = frozenset({
    "근로계약", "근로시간", "근로자", "급여", "부당", "부당해고", "산재", "야간근로", "임금",
    "월급", "최저임금", "평균임금", "퇴직금", "퇴직급여", "해고", "휴게시간", "휴업수당",
})


def allowed_terms() -> set[str]:
    """블라인드 문항에 나와도 되는 일반 용어와 지원 법령명."""
    return set(PLAIN_LEGAL_TERMS) | {terms.compact(name) for name in terms.LABOR_LAWS}


def knowledge_signals() -> list[tuple[str, str, bool]]:
    """지식베이스의 매칭 신호를 (원문, 출처, 매칭기 사용)으로 모은다.

    쟁점·레코드 검색어는 문항에 그대로 들어 있어야 매칭되고(부분 문자열),
    레코드 별칭은 조사 하나를 건너뛰어도 매칭되므로 실제 매칭기로도 확인한다.
    """
    signals = [(alias, f"쟁점 별칭({topic.legal})", False)
               for topic in terms.TOPICS for alias in topic.aliases]
    for document in retrieval._documents():
        signals.extend((alias, f"레코드 별칭({document['id']})", True)
                       for alias in document["aliases"])
        signals.extend((seed, f"레코드 검색어({document['id']})", False)
                       for seed in document["search_terms"])
    # 조합 규칙의 판별어(누가·무엇이에 해당하는 절반)도 튜닝 신호다. 맥락어('시간', '적용')는
    # 일상어라 블라인드 문항에 나와도 신호로 보지 않고, 규칙 발동 여부는 따로 확인한다.
    signals.extend((marker, f"조합 판별어({law} 제{article}조)", False)
                   for markers, _, law, article in terms.COMBINATIONS for marker in markers)
    return signals


def blind_reuse_problems(cases: list[dict[str, Any]]) -> list[str]:
    """블라인드 문항이 튜닝 별칭·레코드 검색어를 그대로 쓰면 문제를 모은다."""
    allowed, signals, problems = allowed_terms(), knowledge_signals(), []
    for case in cases:
        question = case["question"]
        normalized = terms.compact(question)
        words = unicodedata.normalize("NFKC", question).casefold()
        for raw, source, uses_matcher in signals:
            value = terms.compact(raw)
            if len(value) < 2 or value in allowed:
                continue
            if value in normalized or (uses_matcher and
                                       retrieval._matches_alias(raw, normalized, words)):
                problems.append(f"{case['id']}: '{raw}' ← {source}")
    return problems


def blind_duplicate_problems(blind: list[dict[str, Any]],
                             tuning: list[dict[str, Any]]) -> list[str]:
    """블라인드 문항이 튜닝 문항과 같은 질문이면 블라인드가 아니다."""
    tuning_questions = {terms.compact(case["question"]) for case in tuning}
    return [f"{case['id']}: 튜닝 문항과 같은 질문입니다."
            for case in blind if terms.compact(case["question"]) in tuning_questions]


def blind_combination_problems(cases: list[dict[str, Any]]) -> list[str]:
    """블라인드 문항이 개념 조합 규칙을 발동시키면 그 사실을 모은다.

    조합 규칙은 블라인드가 놓친 조문을 잡으려고 만든 것이라, 발동하는 문항의 결과는 규칙과
    무관한 검증값이 아니다. 문항은 고정이므로 지우지 않고 오염 기록에 남겨 따로 센다.
    """
    problems = []
    for case in cases:
        for law, article in terms.combination_articles(case["question"]):
            problems.append(f"{case['id']}: 조합 규칙이 {law} 제{article}조를 가리킵니다.")
    return problems


def blind_contamination(cases: list[dict[str, Any]]) -> list[str]:
    """블라인드가 튜닝 신호(별칭·검색어·조합 판별어·조합 발동)와 겹치는 모든 지점."""
    return blind_reuse_problems(cases) + blind_combination_problems(cases)


def blind_contamination_problems(cases: list[dict[str, Any]],
                                path: str | Path = CONTAMINATION_PATH) -> list[str]:
    """기록에 없는 새 겹침만 문제로 돌려준다.

    블라인드는 고정이라 이미 알려진 겹침은 고칠 수 없다. 대신 `blind_qa.contamination.json`에
    문항별로 남겨 두고, 규칙을 넓혀 새 문항이 겹치면 실패하게 한다.
    """
    record = json.loads(Path(path).read_text(encoding="utf-8"))
    known = set(record.get("recorded") or [])
    return [finding for finding in blind_contamination(cases) if finding not in known]


def blind_contaminated_ids(cases: list[dict[str, Any]]) -> set[str]:
    """조합 규칙·튜닝 신호와 겹치는 블라인드 문항 id. 이 문항은 독립 검증값이 아니다."""
    return {finding.split(":", 1)[0] for finding in blind_contamination(cases)
            if ":" in finding}


def structural_hits(cases: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """구조 신호(낱말 결합 규칙)가 걸린 문항과 조문. 겹침이 아니라 일반 규칙이다."""
    return [(case["id"], f"{law} {article}")
            for case in cases
            for law, article in terms.structural_articles(case["question"])]


def structural_summary(cases: list[dict[str, Any]]) -> str:
    """구조 신호 건수와 걸린 문항 수를 한 줄 문구로 만든다."""
    hits = structural_hits(cases)
    return f"구조 신호 {len(hits)}건(문항 {len({case_id for case_id, _ in hits})}개)"


def scope_consistency_problems(cases: list[dict[str, Any]], label: str,
                              reference_date: str = "2026-12-08") -> list[str]:
    """범위 밖 문항이 범위 내로, 범위 내 문항이 범위 밖으로 판정되는지 확인한다."""
    problems = []
    for case in cases:
        citations, _ = references.split_question_references(case["question"])
        hits = [(law, article) for law, article, _ in citations]
        supported, unsupported = references.split_article_scope(hits)
        topics = terms.matched_topics(case["question"], case.get("categories"))
        workplace = retrieval.retrieve_workplace_context(
            case["question"], reference_date, {})
        matches = workplace.get("matches", [])
        excluded = scope.excluded(case["question"], supported, unsupported,
                                 topics, matches)
        citation_out_of_scope = bool(unsupported)
        if case.get("expect_out_of_scope") or citation_out_of_scope:
            if not excluded:
                problems.append(f"{label}: 범위 밖 문항이 범위 내로 판정됩니다 {case['id']}")
        elif excluded:
            problems.append(f"{label}: 범위 내 문항이 범위 밖으로 판정됩니다 {case['id']}")
    return problems


def document_duplicate_problems(documents: list[dict[str, Any]],
                               others: list[dict[str, Any]]) -> list[str]:
    """문서셋 문항이 질문셋과 같은 문장이면 독립 측정이 아니다."""
    known = {terms.compact(case["question"]) for case in others}
    return [f"{case['id']}: 다른 평가셋과 같은 문장입니다."
            for case in documents if terms.compact(case["question"]) in known]


def validate_cases(cases: list[dict[str, Any]]) -> list[str]:
    problems = []
    seen = set()
    for index, case in enumerate(cases):
        name = case.get("id") or f"#{index}"
        if not case.get("id"):
            problems.append(f"{name}: id가 없습니다.")
        elif case["id"] in seen:
            problems.append(f"{name}: id가 중복됩니다.")
        seen.add(case.get("id"))
        if not str(case.get("question") or "").strip():
            problems.append(f"{name}: question이 없습니다.")
        expectations = [bool(case.get("expect_any")), bool(case.get("expect_empty")),
                        bool(case.get("expect_out_of_scope"))]
        if not any(expectations):
            problems.append(f"{name}: expect_any, expect_empty, expect_out_of_scope 중 하나가 필요합니다.")
        if sum(expectations) > 1:
            problems.append(f"{name}: 기대값은 expect_any, expect_empty, expect_out_of_scope 중 하나만 쓸 수 있습니다.")
    return problems


def rank_of(case: dict[str, Any], articles: list[dict[str, Any]]) -> int | None:
    """기대 조문이 처음 나온 순위(1부터). 없으면 None."""
    expected = case.get("expect_any") or []
    law = case.get("expect_law")
    for index, article in enumerate(articles, 1):
        if article.get("article") in expected and (not law or article.get("law") == law):
            return index
    return None


def rates(rows: list[dict[str, Any]]) -> dict[str, Any]:
    scored = [row for row in rows if row["expected"]]
    total = len(scored)
    hit1 = sum(1 for row in scored if row["rank"] == 1)
    hit3 = sum(1 for row in scored if row["rank"] and row["rank"] <= 3)
    mrr = sum(1.0 / row["rank"] for row in scored if row["rank"]) / total if total else 0.0
    return {
        "scored": total, "hit_at_1": hit1, "hit_at_3": hit3,
        "hit_at_1_rate": round(hit1 / total, 3) if total else 0.0,
        "hit_at_3_rate": round(hit3 / total, 3) if total else 0.0,
        "mrr": round(mrr, 3),
    }


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    empty_rows = [row for row in rows if not row["expected"]]
    splits = dict.fromkeys(row.get("split", "all") for row in rows)
    return {
        "cases": len(rows), **rates(rows),
        "empty_cases": len(empty_rows),
        "empty_correct": sum(1 for row in empty_rows if row["ok"]),
        "out_of_scope_cases": sum(1 for row in rows if row.get("out_of_scope")),
        "out_of_scope_correct": sum(1 for row in rows if row.get("out_of_scope") and row["ok"]),
        "errors": sum(1 for row in rows if row["status"] == "error"),
        "by_split": {name: rates([row for row in rows
                                  if row.get("split", "all") == name])
                     for name in splits},
    }


def evaluate(cases: list[dict[str, Any]], reference_date: str, limit: int = 3) -> list[dict[str, Any]]:
    rows = []
    for case in cases:
        result = search.search_law_articles(case["question"], reference_date,
                                            case.get("categories"), limit)
        articles = result["data"].get("articles") or []
        returned = [f'{item["law"]} {item["article"]}' for item in articles]
        split = case.get("split", "all")
        if case.get("expect_empty"):
            rows.append({"id": case["id"], "split": split, "kind": case.get("kind"),
                         "expected": [], "rank": None,
                         "ok": result["status"] == "empty" and not articles,
                         "status": result["status"], "returned": returned,
                         "expect_law": None, "top": returned[0] if returned else None,
                         "out_of_scope": bool(result["data"].get("out_of_scope"))})
            continue
        if case.get("expect_out_of_scope"):
            notice = result["data"].get("out_of_scope") or {}
            rows.append({"id": case["id"], "split": split, "kind": case.get("kind"),
                         "expected": [], "rank": None,
                         "ok": result["status"] == "empty" and bool(notice) and not articles,
                         "status": result["status"], "returned": returned,
                         "expect_law": None, "top": returned[0] if returned else None,
                         "out_of_scope": bool(notice)})
            continue
        rank = rank_of(case, articles)
        rows.append({"id": case["id"], "split": split, "kind": case.get("kind"),
                     "expected": list(case.get("expect_any") or []),
                     "expect_law": case.get("expect_law"),
                     "top": returned[0] if returned else None,
                     "out_of_scope": False,
                     "rank": rank, "ok": rank is not None, "status": result["status"],
                     "returned": returned})
    return rows


def evaluate_with_rule(cases: list[dict[str, Any]], reference_date: str, limit: int,
                       specificity_rank: bool) -> list[dict[str, Any]]:
    """순위 감점 규칙을 켜거나 끄고 평가한다. 다른 호출에 영향이 남지 않게 되돌린다."""
    previous = search.SPECIFICITY_RANK
    search.SPECIFICITY_RANK = specificity_rank
    try:
        return evaluate(cases, reference_date, limit)
    finally:
        search.SPECIFICITY_RANK = previous


def strict_top(row: dict[str, Any]) -> bool:
    """1위로 반환된 조문이 기대 조문 중 하나와 정확히 같은지(대안 허용 없이) 확인한다."""
    return bool(row.get("top") and row.get("expect_law") and row["top"] in
                {f'{row["expect_law"]} {article}' for article in row["expected"]})


def compare_rank_rules(with_rule: list[dict[str, Any]],
                       without_rule: list[dict[str, Any]]) -> None:
    """감점 규칙 적용/미적용 결과를 지표와 문항별 순위로 비교해 출력한다."""
    on, off = summarize(with_rule), summarize(without_rule)
    print("== 순위 감점 규칙 적용 vs 미적용 ==", flush=True)
    print(f"{'지표':<10}{'적용':>8}{'미적용':>8}{'차이':>9}", flush=True)
    for key, label in (("hit_at_1", "hit@1"), ("hit_at_3", "hit@3"), ("mrr", "MRR")):
        print(f"{label:<10}{on[key]:>8}{off[key]:>8}{on[key] - off[key]:>+9.3f}", flush=True)
    for split in on["by_split"]:
        left, right = on["by_split"][split], off["by_split"][split]
        print(f"[{split}] hit@1 {left['hit_at_1']}/{left['scored']} → {right['hit_at_1']}/{right['scored']}"
              f", hit@3 {left['hit_at_3']}/{left['scored']} → {right['hit_at_3']}/{right['scored']}"
              f", mrr {left['mrr']} → {right['mrr']}", flush=True)
    # expect_any는 대안 조문을 허용하므로, 1위 조문 자체가 달라지는지를 따로 센다.
    scored_on = [row for row in with_rule if row["expected"]]
    strict_on = sum(1 for row in scored_on if strict_top(row))
    strict_off = sum(1 for row in without_rule if row["expected"] and strict_top(row))
    print(f"1위 조문 정확 일치: 적용 {strict_on}/{len(scored_on)} → 미적용 {strict_off}/{len(scored_on)}", flush=True)
    top_changed = [(left, right) for left, right in zip(with_rule, without_rule)
                   if left.get("top") != right.get("top")]
    print(f"== 1위 조문이 달라진 문항 {len(top_changed)}건 ==", flush=True)
    for left, right in top_changed:
        print(f"{left['id']:<32} 적용={left['top'] or '없음'} | 미적용={right['top'] or '없음'}", flush=True)
    changed = [(left, right) for left, right in zip(with_rule, without_rule)
               if left["rank"] != right["rank"]]
    print(f"== 기대 조문 순위가 달라진 문항 {len(changed)}건 ==", flush=True)
    for left, right in changed:
        print(f"{left['id']:<32} 적용={left['rank'] or '-'}위 미적용={right['rank'] or '-'}위 "
              f"기대={', '.join(left['expected']) or '빈 결과'}", flush=True)


def print_rows(rows: list[dict[str, Any]]) -> None:
    for row in rows:
        print(f"{'OK  ' if row['ok'] else 'MISS'} {row['id']:<30} "
              f"rank={row['rank'] or '-'} status={row['status']:<7} "
              f"returned={', '.join(row['returned'][:3]) or '없음'}", flush=True)


def print_rates(rows: list[dict[str, Any]], label: str, suffix: str = "") -> dict[str, Any]:
    """지표 한 줄. 블라인드·독립 블라인드·문서셋이 같은 계산을 되풀이하지 않게 한다."""
    summary = rates(rows)
    print(f"[{label}] scored={summary['scored']} hit@1={summary['hit_at_1_rate']} "
          f"hit@3={summary['hit_at_3_rate']} mrr={summary['mrr']}{suffix}", flush=True)
    return summary


def print_blind(rows: list[dict[str, Any]], contaminated: set[str],
                label: str = "blind") -> dict[str, Any]:
    """블라인드 전체와, 조합 규칙·튜닝 신호와 겹치지 않는 문항만의 지표를 같이 출력한다."""
    total = print_rates(rows, label)
    clean_rows = [row for row in rows if row["id"] not in contaminated]
    excluded = sum(1 for row in rows if row["id"] in contaminated and row["expected"])
    return print_rates(clean_rows, f"{label}-clean",
                       f" (조합 규칙·튜닝 신호와 겹치는 {excluded}건 제외)")


def print_documents(rows: list[dict[str, Any]]) -> dict[str, Any]:
    print("== 문서셋: 계약서 조항·급여명세서 항목 ==", flush=True)
    print_rows(rows)
    summary = rates(rows)
    for kind in ("contract", "payslip"):
        kind_rates = rates([row for row in rows if row["kind"] == kind])
        print(f"[{kind}] scored={kind_rates['scored']} hit@1={kind_rates['hit_at_1_rate']} "
              f"hit@3={kind_rates['hit_at_3_rate']} mrr={kind_rates['mrr']}", flush=True)
    print(f"[document] scored={summary['scored']} hit@1={summary['hit_at_1_rate']} "
          f"hit@3={summary['hit_at_3_rate']} mrr={summary['mrr']}", flush=True)
    return summary


def has_errors(*groups: list[dict[str, Any]]) -> bool:
    return any(row["status"] == "error" for rows in groups for row in rows)


def write_json(path: str | Path, payload: dict[str, Any]) -> None:
    Path(path).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--reference-date", default=drf.today_in_korea().isoformat())
    parser.add_argument("--limit", type=int, default=3)
    parser.add_argument("--json", dest="json_path", metavar="PATH")
    parser.add_argument("--validate", action="store_true",
                        help="골든셋 형식만 확인하고 법제처 API를 호출하지 않습니다.")
    parser.add_argument("--fail-under", type=float, metavar="RATE",
                        help="튜닝셋 hit@3 비율이 이 값보다 낮으면 종료 코드 1을 반환합니다.")
    parser.add_argument("--fail-under-blind", type=float, metavar="RATE",
                        help="고정 블라인드셋 hit@1 비율이 이 값보다 낮으면 종료 코드 1을 반환합니다.")
    parser.add_argument("--blind-only", action="store_true",
                        help="고정 블라인드셋만 평가합니다(튜닝셋 미실행).")
    parser.add_argument("--independent-only", action="store_true",
                        help="조합 규칙과 겹치지 않게 새로 쓴 독립 블라인드셋만 평가합니다.")
    parser.add_argument("--fresh-only", action="store_true",
                        help="지금 쓰는 신호·별칭을 쓰지 않은 새 블라인드셋만 평가합니다.")
    parser.add_argument("--ab-rank", action="store_true",
                        help="순위 감점 규칙을 켠 경우와 끈 경우를 차례로 평가해 비교합니다.")
    parser.add_argument("--no-specificity-rank", action="store_true",
                        help="이번 실행에서만 순위 감점 규칙을 끕니다.")
    parser.add_argument("--documents-only", action="store_true",
                        help="계약서 조항·급여명세서 문서셋만 평가합니다.")
    args = parser.parse_args(argv)

    cases = load_cases()
    blind = load_blind_cases()
    independent = load_blind_cases(INDEPENDENT_PATH)
    fresh = load_blind_cases(FRESH_PATH)
    documents = load_document_cases()
    fresh_overlaps = blind_contamination(fresh)
    fresh_structural = structural_hits(fresh)
    independent_overlaps = blind_contamination(independent)
    independent_ids = {finding.split(":", 1)[0] for finding in independent_overlaps
                       if ":" in finding}
    problems = [f"튜닝셋: {problem}" for problem in validate_cases(cases)]
    problems += [f"튜닝셋: {problem}" for problem in
                 scope_consistency_problems(cases, "튜닝셋", args.reference_date)]
    problems += [f"블라인드: {problem}" for problem in validate_cases(blind)]
    problems += [f"블라인드: {problem}" for problem in verify_blind_lock(blind)]
    problems += [f"블라인드: {problem}" for problem in blind_contamination_problems(blind)]
    problems += [f"블라인드: {problem}" for problem in blind_duplicate_problems(blind, cases + documents)]
    problems += [f"블라인드: {problem}" for problem in scope_consistency_problems(blind, "블라인드", args.reference_date)]
    problems += [f"독립 블라인드: {problem}" for problem in validate_cases(independent)]
    problems += [f"독립 블라인드: {problem}" for problem in
                 verify_blind_lock(independent, INDEPENDENT_LOCK_PATH)]
    # 이 세트는 겹침이 없도록 작성했으므로, 겹침이 생기면 기록이 아니라 오류다.
    problems += [f"독립 블라인드: 겹침 {problem}" for problem in independent_overlaps]
    problems += [f"독립 블라인드: {problem}" for problem in
                 blind_duplicate_problems(independent, cases + blind + documents)]
    problems += [f"독립 블라인드: {problem}" for problem in
                 scope_consistency_problems(independent, "독립 블라인드", args.reference_date)]
    problems += [f"새 블라인드: {problem}" for problem in validate_cases(fresh)]
    problems += [f"새 블라인드: {problem}" for problem in
                 verify_blind_lock(fresh, FRESH_LOCK_PATH)]
    # 이 세트는 지금 쓰는 별칭·조합 판별어·구조 신호를 하나도 쓰지 않았다. 하나라도 걸리면
    # 측정값이 신호의 힘을 재는 값이 되므로 기록이 아니라 오류로 둔다.
    problems += [f"새 블라인드: 신호 겹침 {problem}" for problem in fresh_overlaps]
    problems += [f"새 블라인드: 구조 신호 {case_id} → {article} (0건이어야 합니다)"
                 for case_id, article in fresh_structural]
    problems += [f"새 블라인드: {problem}" for problem in
                 scope_consistency_problems(fresh, "새 블라인드", args.reference_date)]
    problems += [f"새 블라인드: {problem}" for problem in
                 blind_duplicate_problems(fresh, cases + blind + independent + documents)]
    problems += [f"문서셋: {problem}" for problem in validate_cases(documents)]
    problems += [f"문서셋: {problem}" for problem in
                 document_duplicate_problems(documents, cases + blind + independent + fresh)]
    if problems:
        for problem in problems:
            print(f"형식 오류: {problem}", flush=True)
        return 2
    contaminated = blind_contaminated_ids(blind)
    if args.validate:
        print(f"튜닝셋 {len(cases)}건, 고정 블라인드 {len(blind)}건, "
              f"독립 블라인드 {len(independent)}건, 새 블라인드 {len(fresh)}건, "
              f"문서셋 {len(documents)}건의 형식과 지문이 올바릅니다.", flush=True)
        print(f"블라인드 오염 기록: {len(blind_contamination(blind))}건"
              f"(문항 {len(contaminated)}개) — 이 문항은 블라인드 지표에서 따로 셉니다.", flush=True)
        for label, dataset in (("튜닝셋", cases), ("고정 블라인드", blind),
                               ("독립 블라인드", independent), ("새 블라인드", fresh)):
            count = sum(1 for case in dataset if case.get("expect_out_of_scope"))
            print(f"{label} 범위 밖 문항: {count}건", flush=True)
        print(f"독립 블라인드 겹침: {len(independent_overlaps)}건"
              f"(문항 {len(independent_ids)}개)", flush=True)
        print(f"독립 블라인드 {structural_summary(independent)} "
              f"— 구조 신호는 별칭·조합 판별어가 아니라 일반 낱말 결합 규칙입니다.", flush=True)
        for case_id, article in structural_hits(independent):
            print(f"  {case_id}: {article}", flush=True)
        print(f"새 블라인드 {len(fresh)}건: 신호·별칭 겹침 {len(fresh_overlaps)}건, "
              f"{structural_summary(fresh)}", flush=True)
        return 0

    if args.ab_rank:
        with_rule = evaluate_with_rule(cases, args.reference_date, args.limit, True)
        without_rule = evaluate_with_rule(cases, args.reference_date, args.limit, False)
        compare_rank_rules(with_rule, without_rule)
        blind_on = evaluate_with_rule(blind, args.reference_date, args.limit, True)
        blind_off = evaluate_with_rule(blind, args.reference_date, args.limit, False)
        left, right = rates(blind_on), rates(blind_off)
        print(f"[blind] hit@1 {left['hit_at_1']}/{left['scored']} → {right['hit_at_1']}/{right['scored']}"
              f", hit@3 {left['hit_at_3']}/{left['scored']} → {right['hit_at_3']}/{right['scored']}"
              f", mrr {left['mrr']} → {right['mrr']}", flush=True)
        print(f"cache={drf.cache_stats()}", flush=True)
        if args.json_path:
            write_json(args.json_path, {
                "with_rule": {"summary": summarize(with_rule), "rows": with_rule},
                "without_rule": {"summary": summarize(without_rule), "rows": without_rule},
                "blind": {"with_rule": blind_on, "without_rule": blind_off},
            })
        errors = sum(summarize(rows)["errors"] for rows in (with_rule, without_rule, blind_on, blind_off))
        return 2 if errors else 0

    blind_rows = evaluate_with_rule(blind, args.reference_date, args.limit,
                                   not args.no_specificity_rank)
    if args.blind_only:
        print("== 고정 블라인드 세트 (수정 금지) ==", flush=True)
        print_rows(blind_rows)
        clean = print_blind(blind_rows, contaminated)
        print(json.dumps({"blind": rates(blind_rows), "blind_clean": clean}, ensure_ascii=False),
              flush=True)
        if args.json_path:
            write_json(args.json_path, {"summary": rates(blind_rows), "rows": blind_rows,
                                        "blind_clean": clean,
                                        "contaminated": contaminated,
                                        "structural_hits": [
                                            {"id": case_id, "article": article}
                                            for case_id, article in structural_hits(blind)]})
        if has_errors(blind_rows):
            return 2
        if args.fail_under_blind is not None and clean["hit_at_1_rate"] < args.fail_under_blind:
            return 1
        return 0

    if args.independent_only:
        rows = evaluate_with_rule(independent, args.reference_date, args.limit,
                                  not args.no_specificity_rank)
        print("== 독립 블라인드 세트 (조합 규칙·튜닝 신호와 겹치지 않게 새로 씀) ==", flush=True)
        print_rows(rows)
        print_rates(rows, "independent", f" ({structural_summary(independent)})")
        if has_errors(rows):
            return 2
        if args.json_path:
            write_json(args.json_path, {"summary": rates(rows), "rows": rows,
                                        "structural_hits": [
                                            {"id": case_id, "article": article}
                                            for case_id, article in structural_hits(independent)]})
        return 0

    if args.fresh_only:
        rows = evaluate_with_rule(fresh, args.reference_date, args.limit,
                                  not args.no_specificity_rank)
        print("== 새 블라인드 세트 (지금 신호·별칭을 쓰지 않은 문항) ==", flush=True)
        print_rows(rows)
        print_rates(rows, "fresh", f" ({structural_summary(fresh)})")
        if has_errors(rows):
            return 2
        if args.json_path:
            write_json(args.json_path, {"summary": rates(rows), "rows": rows,
                                        "structural_hits": [
                                            {"id": case_id, "article": article}
                                            for case_id, article in structural_hits(fresh)]})
        return 0

    if args.documents_only:
        document_rows = evaluate_with_rule(documents, args.reference_date, args.limit,
                                          not args.no_specificity_rank)
        summary = print_documents(document_rows)
        if has_errors(document_rows):
            return 2
        if args.json_path:
            write_json(args.json_path, {"summary": summary, "rows": document_rows})
        return 0

    rows = evaluate_with_rule(cases, args.reference_date, args.limit,
                              not args.no_specificity_rank)
    summary = summarize(rows)
    summary["blind"] = rates(blind_rows)
    summary["blind_clean"] = rates([row for row in blind_rows if row["id"] not in contaminated])
    print_rows(rows)
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    for name, split_rates in summary["by_split"].items():
        print(f"[{name}] scored={split_rates['scored']} hit@1={split_rates['hit_at_1_rate']} "
              f"hit@3={split_rates['hit_at_3_rate']} mrr={split_rates['mrr']}", flush=True)
    print("== 고정 블라인드 세트 (수정 금지) ==", flush=True)
    print_rows(blind_rows)
    clean = print_blind(blind_rows, contaminated)
    independent_rows = evaluate_with_rule(independent, args.reference_date, args.limit,
                                         not args.no_specificity_rank)
    print("== 독립 블라인드 세트 (조합 규칙·튜닝 신호와 겹치지 않게 새로 씀) ==", flush=True)
    print_rows(independent_rows)
    summary["independent"] = print_rates(independent_rows, "independent",
                                        f" ({structural_summary(independent)})")
    summary["independent_structural_hits"] = [
        {"id": case_id, "article": article}
        for case_id, article in structural_hits(independent)]
    fresh_rows = evaluate_with_rule(fresh, args.reference_date, args.limit,
                                   not args.no_specificity_rank)
    print("== 새 블라인드 세트 (지금 신호·별칭을 쓰지 않은 문항) ==", flush=True)
    print_rows(fresh_rows)
    summary["fresh"] = print_rates(fresh_rows, "fresh", f" ({structural_summary(fresh)})")
    summary["fresh_structural_hits"] = [
        {"id": case_id, "article": article}
        for case_id, article in structural_hits(fresh)]
    document_rows = evaluate_with_rule(documents, args.reference_date, args.limit,
                                      not args.no_specificity_rank)
    summary["document"] = print_documents(document_rows)
    print(f"cache={drf.cache_stats()}", flush=True)
    if args.json_path:
        write_json(args.json_path, {"summary": summary, "rows": rows, "blind": blind_rows,
                                    "independent": independent_rows, "fresh": fresh_rows,
                                    "documents": document_rows})
    if has_errors(rows, blind_rows, independent_rows, fresh_rows, document_rows):
        return 2
    if args.fail_under is not None and summary["hit_at_3_rate"] < args.fail_under:
        return 1
    if args.fail_under_blind is not None and clean["hit_at_1_rate"] < args.fail_under_blind:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
