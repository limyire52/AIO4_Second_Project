"""Deterministic policy gates for the single-agent consultation harness."""
from __future__ import annotations
from typing import Any

def gate_options(*, options: list[str], fallback: str, law_status: str,
                 has_plan: bool, reviewed: bool, wants_amount: bool,
                 has_verified_refs: bool) -> tuple[list[str], str, str | None]:
    gated = list(options)
    reason = None
    if wants_amount and "calculate" in gated and not has_plan:
        gated.remove("calculate"); reason = "calculation_requires_plan"
    # explain is also the existing deterministic path for out-of-scope and
    # missing-evidence responses, so it remains available without citations.
    if fallback not in gated:
        fallback = gated[0] if gated else "finish"
    return gated or ["finish"], fallback, reason

def escalation_reason(*, response: dict[str, Any], question: str, law_status: str) -> str | None:
    if law_status == "error" and not response.get("issue_links"):
        return "legal_evidence_unavailable"
    if response.get("missing_inputs") and not response.get("summary_items"):
        return "insufficient_facts"
    if any(word in question for word in ("신고", "구제", "기한", "괴롭힘", "중대한 체불")):
        return "time_sensitive_or_serious_dispute"
    return None

def build_irac(*, issues: list[dict[str, Any]], role: str,
               has_calculation: bool) -> list[dict[str, Any]]:
    result = []
    for issue in issues:
        refs = [ref for ref in issue.get("law_refs", []) if ref.get("verified") == "verified"]
        facts = [fact.get("field") for fact in issue.get("document_evidence", [])
                 if isinstance(fact, dict) and fact.get("field")]
        result.append({"issue": issue.get("title") or issue.get("label"),
                       "rules": [ref.get("article") for ref in refs],
                       "application": facts,
                       "conclusion_level": "가능성 높음" if refs and (has_calculation or facts or issue.get("assessment")) else "추가 확인 필요",
                       "role": role})
    return result
