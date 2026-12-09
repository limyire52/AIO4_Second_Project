"""Conservative local extraction of user-stated calculation candidates.

These values are evidence candidates, never approved calculator inputs.
"""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Any


AMOUNT = r"(?P<amount>\d{1,3}(?:,\d{3})+|\d+)(?P<scale>만|천)?\s*원"
PATTERNS = (
    ("employee_count", re.compile(r"(?:상시\s*)?(?:근로자|직원|인원)\s*(?P<value>\d{1,5})\s*명"), "명"),
    ("overtime_hours", re.compile(r"(?:연장\s*근로|연장\s*근무|야근)(?:를|을|이|은|은\s*총|\s*총)?\s*(?P<value>\d{1,3}(?:\.\d+)?)\s*시간"), "시간"),
    ("weekly_scheduled_hours", re.compile(r"주\s*(?P<value>\d{1,2}(?:\.\d+)?)\s*시간"), "시간/주"),
    ("monthly_salary", re.compile(r"(?:월급|월\s*급여|기본급)(?:은|이|으로|이\s*월)?\s*" + AMOUNT), "원/월"),
    ("hourly_wage", re.compile(r"(?:시급|시간당\s*임금)(?:은|이)?\s*" + AMOUNT), "원/시간"),
    ("overtime_pay", re.compile(r"(?:연장(?:근로)?수당|야근수당)(?:은|이|으로)?\s*" + AMOUNT), "원"),
)


def extract_narrative_facts(text: str) -> list[dict[str, Any]]:
    """Return exact spans, values and units from text without asking an LLM to infer facts."""
    facts = []
    if not isinstance(text, str):
        return facts
    for field, pattern, unit in PATTERNS:
        for match in pattern.finditer(text):
            raw = match.group("amount") if "amount" in match.groupdict() else match.group("value")
            value = Decimal(raw.replace(",", ""))
            scale = match.groupdict().get("scale")
            if scale:
                value *= 10000 if scale == "만" else 1000
            if value < 0 or value > 1_000_000_000_000:
                continue
            facts.append({"field": field, "value": int(value) if value == int(value) else str(value),
                          "unit": unit, "raw_text": match.group(), "start": match.start(), "end": match.end(),
                          "source_type": "user_text", "needs_confirmation": True})
    return sorted(facts, key=lambda fact: (fact["start"], fact["field"]))


def find_fact_conflicts(narrative_facts: list[dict[str, Any]], documents: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Report only exact field and unit disagreements; never choose a winning value."""
    conflicts = []
    for stated in narrative_facts:
        for document in documents:
            if not document.get("masked"):
                continue
            for extracted in document.get("facts", []):
                if not isinstance(extracted, dict):
                    continue
                if (extracted.get("field") != stated["field"] or extracted.get("unit") != stated["unit"]):
                    continue
                try:
                    value = Decimal(str(extracted["value"]).replace(",", ""))
                except (ValueError, KeyError, InvalidOperation):
                    continue
                if value != Decimal(str(stated["value"])):
                    conflicts.append({"field": stated["field"], "user_value": stated["value"],
                                      "document_value": extracted["value"], "file_id": document.get("file_id")})
    return conflicts
