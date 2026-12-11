"""Map issue aliases back to exact user-visible spans after M2 query rewriting."""
from __future__ import annotations

import unicodedata
from typing import Any

from .question_skills import BY_NAME, SKILLS


def _compact_with_offsets(text: str) -> tuple[str, list[int]]:
    parts: list[str] = []
    offsets: list[int] = []
    for index, character in enumerate(text):
        for normalized in unicodedata.normalize("NFKC", character).casefold():
            if not normalized.isspace():
                parts.append(normalized)
                offsets.append(index)
    return "".join(parts), offsets


def issue_highlights(issue: dict[str, Any], source_text: str,
                     focus: dict[str, Any]) -> list[dict[str, Any]]:
    """Never reuse M2 offsets, which refer to a rewritten query."""
    text = source_text[:4000]
    label = str(issue.get("label") or "")
    selected = BY_NAME.get(focus.get("skill"))
    if selected is not None and any(term in label for term in selected.issue_terms):
        skills = [selected]
    else:
        skills = [skill for skill in SKILLS if any(term in label for term in skill.issue_terms)][:2]
    aliases = [alias for skill in skills for alias in skill.aliases]
    if not aliases and label:
        aliases = [label]
    compact, offsets = _compact_with_offsets(text)
    spans: dict[tuple[int, int], dict[str, Any]] = {}
    for alias in sorted(aliases, key=len, reverse=True):
        needle, _ = _compact_with_offsets(alias)
        if not needle:
            continue
        start_at = 0
        while (index := compact.find(needle, start_at)) >= 0:
            start, end = offsets[index], offsets[index + len(needle) - 1] + 1
            spans[(start, end)] = {"start": start, "end": end, "text": text[start:end]}
            start_at = index + len(needle)
    ordered = sorted(spans.values(), key=lambda item: (item["start"], -item["end"]))
    chosen: list[dict[str, Any]] = []
    for item in ordered:
        if not chosen or item["start"] >= chosen[-1]["end"]:
            chosen.append(item)
    return chosen[:8]
