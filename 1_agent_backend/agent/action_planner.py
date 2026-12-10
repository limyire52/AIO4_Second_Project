"""Choose the next action from bounded, non-sensitive status codes."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict

# Design reference (no copied source): https://github.com/langchain-ai/langgraph (MIT).
# The model receives only fixed status codes, booleans and counts. No user text, facts or document data.
ROOT = Path(__file__).resolve().parents[2]
Action = Literal["laws", "assemble", "calculate", "explain", "finish"]


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    action: Action
    reason_code: Literal["lookup", "retry", "calculate", "enough", "missing", "error"]


def choose_action(options: list[Action], *, law_status: Literal["none", "success", "empty", "missing_input", "error"],
                  has_plan: bool, reviewed: bool, retry_count: int, fallback: Action, client=None) -> Decision:
    """Constrained model choice with a deterministic fallback and an action allowlist."""
    if len(options) == 1:
        return Decision(action=options[0], reason_code="lookup" if options[0] == "laws" else "enough")
    load_dotenv(ROOT / ".env", override=False)
    if not os.getenv("OPENAI_API_KEY") and client is None:
        return Decision(action=fallback, reason_code="retry" if fallback == "laws" else "enough")
    try:
        if client is None:
            from openai import OpenAI
            client = OpenAI(timeout=4.0, max_retries=0)
        result = client.responses.parse(
            model=os.getenv("M1_PLANNER_MODEL", os.getenv("OPENAI_MODEL", "gpt-6.2-sol")),
            instructions=(
                "options에 있는 다음 action만 선택하세요. 법령 결과가 empty이고 재시도 가능하면 laws를 우선하세요. "
                "has_plan=true일 때 calculate를 선택할 수 있습니다. reviewed=false이면 계산 Tool은 부족한 승인·입력만 확인합니다. "
                "사유는 정해진 reason_code 하나만 반환하세요."
            ),
            input=json.dumps({"options": options, "law_status": law_status,
                              "has_plan": has_plan, "reviewed": reviewed, "retry_count": retry_count}),
            text_format=Decision, store=False,
        )
        decision = result.output_parsed
        if decision is not None and decision.action in options:
            return decision
    except Exception:
        pass
    return Decision(action=fallback, reason_code="retry" if fallback == "laws" else "enough")
