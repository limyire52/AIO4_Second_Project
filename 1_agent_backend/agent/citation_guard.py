"""M1 설명문에 새로 등장한 법령·판례 인용을 M2 결과와 대조한다."""
from __future__ import annotations

import re
from typing import Any

# 설계 참고 (코드 복사 없음):
# https://github.com/WenzhuoXu/lawgent/blob/main/legal_helper/citations/validate.py (MIT)
# https://github.com/maantano/lemini-pub (MIT, 인용을 검색 근거와 대조하는 흐름)
# kimlawtech/korean-domain-agent의 citation_guard.py는 PolyForm-NC이므로 사용하지 않음.
ARTICLE_RE = re.compile(r"제\s*\d+\s*조(?:의\s*\d+)?(?:\s*제\s*\d+\s*항)?")
CASE_RE = re.compile(r"(?<!\d)\d{2,4}[가-힣]{1,3}\d{3,}(?!\d)")
LAW_RE = re.compile(r"([가-힣·]{2,30}법(?:률)?)\s*(제\s*\d+\s*조(?:의\s*\d+)?(?:\s*제\s*\d+\s*항)?)")
QUANTITY_RE = re.compile(r"(?<!\d)\d[\d,]*(?:\.\d+)?\s*(?:원|시간|개월|일|년)")
SENTENCE_RE = re.compile(r"(?<=[.!?。])\s+")


def _compact(value: str) -> str:
    return re.sub(r"\s+", "", value)


def unsupported_citations(description: str, refs: list[dict[str, Any]],
                          precedents: list[dict[str, Any]]) -> list[str]:
    """확인된 M2 근거에 없는 명시적 인용을 반환한다. 의미적 타당성 판정은 하지 않는다."""
    allowed_laws = {(_compact(ref["law"]), _compact(ref["article"]))
                    for ref in refs if ref.get("verified") == "verified"
                    and isinstance(ref.get("law"), str) and isinstance(ref.get("article"), str)}
    allowed_articles = {article for _, article in allowed_laws}
    allowed_cases = {_compact(case["case_no"]) for case in precedents
                     if isinstance(case, dict) and isinstance(case.get("case_no"), str)}
    rejected: list[str] = []
    full_spans = []
    for match in LAW_RE.finditer(description):
        citation = (_compact(match.group(1)), _compact(match.group(2)))
        full_spans.append(match.span(2))
        if citation not in allowed_laws:
            rejected.append(match.group(0))
    for match in ARTICLE_RE.finditer(description):
        if any(start <= match.start() and match.end() <= end for start, end in full_spans):
            continue
        if _compact(match.group(0)) not in allowed_articles:
            rejected.append(match.group(0))
    for match in CASE_RE.finditer(description):
        if _compact(match.group(0)) not in allowed_cases:
            rejected.append(match.group(0))
    return list(dict.fromkeys(rejected))


SAFE_DESCRIPTION = "설명의 인용을 확인하지 못했습니다. 표시된 법령 원문을 확인하세요."


def _replace_in_matched(response: dict[str, Any], topic_id: int, text: str) -> None:
    """검증에서 바꾼 설명을 사용자 화면의 같은 쟁점 사본에도 적용한다.

    matched_issues와 answer는 summary_items보다 먼저 만들어지므로, 검증 결과를
    전파하지 않으면 미확인 문장이 화면에 남는다.
    """
    for issue in response.get("matched_issues") or []:
        if isinstance(issue, dict) and issue.get("issue_id") == topic_id:
            issue["description"] = text


def _invented_numbers(text: str, allowed_text: str) -> list[str]:
    return [match.group(0) for match in QUANTITY_RE.finditer(text)
            if _compact(match.group(0)) not in _compact(allowed_text)]


def _filtered(description: str, refs: list[dict[str, Any]], precedents: list[dict[str, Any]],
              allowed_text: str) -> tuple[str, list[str]]:
    """검증에 실패한 문장만 버리고 나머지 설명은 유지한다."""
    kept, problems = [], []
    for sentence in SENTENCE_RE.split(description):
        if not sentence.strip():
            continue
        rejected = unsupported_citations(sentence, refs, precedents)
        invented = _invented_numbers(sentence, allowed_text)
        if rejected or invented:
            problems.append("AI 설명의 출처·수치 확인" if invented
                            else "AI 설명의 법령·판례 인용 확인")
            continue
        kept.append(sentence.strip())
    return " ".join(kept), problems


def validate_response(response: dict[str, Any]) -> dict[str, Any]:
    """근거 없는 인용이 있는 문장만 제거하고 부분 결과로 표시한다."""
    for item in response.get("summary_items", []):
        refs = item.get("law_refs") or []
        if not refs:
            continue
        # M1: 생성 문장에 새 금액·시간·기간이 나타나면 확인된 입력·출처와 대조한다.
        allowed_text = " ".join(str(value) for value in (
            response.get("highlight_text", ""),
            *(ref.get("summary", "") for ref in refs),
            *(fact.get("raw_text", "") for document in response.get("documents", [])
              for fact in document.get("facts", []) if isinstance(fact, dict)),
        ))
        kept, problems = _filtered(item.get("description", ""), refs,
                                   response.get("precedents", []), allowed_text)
        if not problems:
            continue
        item["description"] = kept or SAFE_DESCRIPTION
        _replace_in_matched(response, item["topic_id"], item["description"])
        response.setdefault("missing_inputs", []).extend(problems)
        response["status"] = "partial"
    response["missing_inputs"] = list(dict.fromkeys(response.get("missing_inputs", [])))
    return response
