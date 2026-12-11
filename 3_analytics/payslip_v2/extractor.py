"""Additive two-column payslip adapter over the existing masked M3 result."""
from __future__ import annotations

import re
from collections import Counter
from decimal import Decimal
from typing import Any

AMOUNT = re.compile(r"^\s*([+-]?\d[\d,]*)\s*원?\s*$")
TOTALS = {"지급액계": ("지급액계", "지급합계", "급여총액", "총지급액"),
          "공제액계": ("공제액계", "공제합계", "총공제액"),
          "실지급액": ("실지급액", "차인지급액", "실수령액")}
DEDUCTIONS = ("국민연금", "건강보험", "장기요양", "고용보험", "소득세", "지방소득세", "공제")


def _amount(value: Any) -> int | None:
    match = AMOUNT.match(str(value or ""))
    return int(match[1].replace(",", "")) if match else None


def _rows(data: dict[str, Any]) -> list[list[str]]:
    rows = []
    for page in data.get("masked_pages") or []:
        for line in str(page).splitlines():
            cells = [part.strip() for part in re.split(r"\s*[|│｜\t]\s*|\s{2,}", line) if part.strip()]
            if cells:
                rows.append(cells)
    if any(len(row) >= 4 for row in rows):
        return rows
    for page_index, location in enumerate(data.get("source_locations") or []):
        tokens = location.get("ocr_tokens") or []
        page_number = location.get("page")
        page_offset = page_number - 1 if isinstance(page_number, int) and page_number > 0 else page_index
        page_text = (data.get("masked_pages") or [])
        masked_lines = str(page_text[page_offset]).splitlines() if page_offset < len(page_text) else []
        positioned = []
        for token in tokens:
            box = token.get("bbox") or token.get("box") or []
            if len(box) < 4:
                continue
            # M3 OCR uses four corner points; tests and other parsers may use x1,y1,x2,y2.
            x, y = box[0] if isinstance(box[0], (list, tuple)) else box[:2]
            token_id = token.get("id")
            value = token.get("text")
            if not value and isinstance(token_id, int) and 0 <= token_id < len(masked_lines):
                value = masked_lines[token_id]
            if value:
                positioned.append((float(y), float(x), str(value).strip()))
        groups: list[list[tuple[float, float, str]]] = []
        for item in sorted(positioned):
            if groups and abs(item[0] - groups[-1][0][0]) <= 7:
                groups[-1].append(item)
            else:
                groups.append([item])
        for group in groups:
            cells = [item[2] for item in sorted(group, key=lambda item: item[1])]
            if len(cells) >= 2:
                rows.append(cells)
    return rows


def _parse(rows: list[list[str]], alternate: bool) -> tuple[list[dict], list[dict], dict[str, int | None]]:
    paid, deducted = [], []
    totals = {key: None for key in TOTALS}

    def add(name: str, amount: int | None, side: str):
        name = name.strip()
        if amount is None or not name or name in {"금액", "지급", "공제"}:
            return
        for key, aliases in TOTALS.items():
            if any(alias in name.replace(" ", "") for alias in aliases):
                totals[key] = amount
                return
        if side == "지급":
            paid.append({"항목": name.replace("(비과세)", "").strip(), "금액": amount,
                         "비과세": "비과세" in name})
        else:
            deducted.append({"항목": name, "금액": amount})

    for cells in rows:
        if "통상시급" in " ".join(cells) and "근로시간" in " ".join(cells):
            continue
        if len(cells) >= 4:
            left_name, second, third, fourth = cells[:4]
            if alternate and _amount(second) is None and _amount(third) is not None:
                add(left_name, _amount(third), "지급")
                add(second, _amount(fourth), "공제")
            else:
                add(left_name, _amount(second), "지급")
                add(third, _amount(fourth), "공제")
        elif (len(cells) == 3 and _amount(cells[1]) is None and _amount(cells[2]) is not None
              and any(word in cells[1] for word in DEDUCTIONS)):
            # A blank payment cell can coexist with a deduction on the right.
            add(cells[0], 0, "지급")
            add(cells[1], _amount(cells[2]), "공제")
        elif len(cells) == 2:
            name, raw = cells
            side = "공제" if any(word in name for word in DEDUCTIONS) else "지급"
            add(name, _amount(raw), side)
        else:
            line = " ".join(cells)
            match = re.match(r"(.+?)\s*[:：]\s*([\d,]+)\s*원?\s*$", line)
            if match:
                side = "공제" if any(word in match[1] for word in DEDUCTIONS) else "지급"
                add(match[1], _amount(match[2]), side)
    return paid, deducted, totals


def _verify(paid: list[dict], deducted: list[dict], totals: dict[str, int | None]) -> list[str]:
    issues = []
    if totals["지급액계"] is None or sum(item["금액"] for item in paid) != totals["지급액계"]:
        issues.append("지급 항목 합계")
    if totals["공제액계"] is None or sum(item["금액"] for item in deducted) != totals["공제액계"]:
        issues.append("공제 항목 합계")
    if (totals["실지급액"] is None or totals["지급액계"] is None or totals["공제액계"] is None or
            totals["지급액계"] - totals["공제액계"] != totals["실지급액"]):
        issues.append("실지급액")
    return issues


def extract_payslip(document: dict[str, Any]) -> dict[str, Any]:
    """Read masked M3 data; never mutate the existing extract_document_facts result."""
    data = document.get("data", document)
    if data.get("kind") != "payslip":
        raise ValueError("임금명세서가 아닙니다")
    rows = _rows(data)
    candidates = [(*_parse(rows, alternate), alternate) for alternate in (False, True)]
    paid, deducted, totals, alternate = min(candidates, key=lambda entry: len(_verify(*entry[:3])))
    failed = _verify(paid, deducted, totals)
    text = "\n".join(str(page) for page in data.get("masked_pages") or [])
    formulas = []
    for label in ("연장근로수당", "야간근로수당", "휴일근로수당"):
        match = re.search(r"([^\n]*" + label + r"[^\n]*(?:[×xX*]|곱)[^\n]*)", text)
        if not match:
            continue
        expression = match[1]
        numbers = re.findall(r"\d[\d,]*(?:\.\d+)?", expression)
        rate = int(numbers[0].replace(",", "")) if numbers else None
        multiplier = Decimal(numbers[1]) if len(numbers) > 1 else None
        hours_match = re.search(r"(\d+(?:\.\d+)?)\s*시간", expression)
        hours = Decimal(hours_match[1]) if hours_match else None
        item = {"항목": label, "식": expression, "통상시급": rate,
                "배율": float(multiplier) if multiplier is not None else None,
                "근로시간": float(hours) if hours is not None else None}
        amount = next((row["금액"] for row in paid if row["항목"] == label), None)
        if hours is None and amount is not None and rate and multiplier:
            item["역산근로시간"] = float(Decimal(amount) / (Decimal(rate) * multiplier))
        formulas.append(item)
    date_match = re.search(r"지급일\s*[:：]?\s*(20\d{2})[-./년]\s*(\d{1,2})[-./월]\s*(\d{1,2})", text)
    period_match = re.search(r"귀속(?:연월|월)\s*[:：]?\s*(20\d{2})[-./년]\s*(\d{1,2})", text)
    info = {"성명": None, "사번": None,
            "지급일": f"{date_match[1]}-{int(date_match[2]):02d}-{int(date_match[3]):02d}" if date_match else None,
            "귀속연월": f"{period_match[1]}-{int(period_match[2]):02d}" if period_match else None}
    employee = re.search(r"사번\s*[:：]\s*([A-Za-z0-9_-]+)", text)
    if employee:
        info["사번"] = employee[1]
    name = re.search(r"성명\s*[:：]\s*([^\s|]+)", text)
    if name:
        info["성명"] = name[1]
    repeated = [name for side in (paid, deducted) for name, count in Counter(
        item["항목"] for item in side).items() if count > 1] if not failed else []
    return {"지급": paid, "공제": deducted, **totals, "산출식": formulas,
            "기본정보": info, "추출신뢰도": "low" if failed else "high",
            "불일치합계": failed, "반복항목": repeated, "열재매칭": alternate}
