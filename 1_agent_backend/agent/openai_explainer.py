"""검증된 법령 근거만 사용해 쟁점 설명을 생성한다."""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from pydantic import BaseModel, ConfigDict, Field

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_MODEL = "gpt-6.2-sol"


class IssueExplanation(BaseModel):
    model_config = ConfigDict(extra="forbid")
    issue_id: int
    description: str = Field(min_length=1, max_length=600)


class ExplanationBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: list[IssueExplanation]


def generate_explanations(summary_items: list[dict[str, Any]], client: Any = None) -> dict[int, str]:
    """M1 요약의 검증된 조문만 외부에 보내고 설명문을 쟁점 ID로 반환한다."""
    issues = []
    for item in summary_items:
        refs = [
            {key: ref[key] for key in ("law", "article", "summary", "effective_date") if ref.get(key)}
            for ref in item.get("law_refs", []) if ref.get("verified") == "verified"
        ]
        if refs:
            issues.append({"issue_id": item["topic_id"], "label": item["title"], "sources": refs,
                           "unverified_conditions": item.get("assumed_conditions", [])})
    if not issues:
        return {}

    load_dotenv(PROJECT_ROOT / ".env", override=False)
    if not os.getenv("OPENAI_API_KEY"):
        raise RuntimeError("OPENAI_API_KEY is not configured")

    if client is None:
        from openai import OpenAI
        client = OpenAI(timeout=10.0, max_retries=0)
    result = client.responses.parse(
        model=os.getenv("OPENAI_MODEL", DEFAULT_MODEL),
        instructions=(
            "너는 근로기준법 상담가입니다. 상담하듯 먼저 결론을 주고 그 근거를 사용자의 사실에 대입해 설명하세요. "
            "대화에서 확인된 사실, 문서나 법령으로 확정되는 정보는 다시 묻지 말고, 기본값이 있으면 가정하고 밝히세요. "
            "필수값인 대상자·근무시간·시급 또는 임금이 없으면 그중 하나만 묻습니다. "
            "필수값이 있으면 계산 결과를 먼저 제시하고, 보정값은 가정한 뒤 결론 다음에 한 턴에 하나만 묻습니다. "
            "짧은 후속 질문은 직전 대화 맥락으로 해석하세요. "
            "제공된 법령 근거만 이용해 각 쟁점을 한국어 1~2문장으로 설명하세요. "
            "법 적용 여부나 위법 여부를 단정하지 말고, 자료에 없는 조문·금액·판례를 만들지 마세요. 숫자는 계산 결과만 사용하세요. "
            "내부 처리, 도구, 모듈, 상태 정보를 사용자에게 말하지 마세요. "
            "첨부 문서의 유무·판독 성공 여부는 이 입력으로 판단할 수 없으므로 문서가 없다거나 읽지 못했다고 말하지 마세요. "
            "unverified_conditions는 확인되지 않은 조건입니다. 이를 사실로 단정하지 말고, "
            "확인된 법령 기준에 따른 1차 결론과 그 조건이 달라질 때의 분기를 함께 설명하세요. "
            "모든 issue_id에 답하고 법령 근거 목록이나 URL을 출력하지 마세요."
        ),
        input=json.dumps({"issues": issues}, ensure_ascii=False),
        text_format=ExplanationBatch,
        store=False,
    )
    parsed = result.output_parsed
    if parsed is None:
        raise ValueError("OpenAI returned no parsed explanation")
    allowed = {item["issue_id"] for item in issues}
    descriptions = {item.issue_id: item.description.strip() for item in parsed.items
                    if item.issue_id in allowed and item.description.strip()}
    if set(descriptions) != allowed:
        raise ValueError("OpenAI returned incomplete issue explanations")
    return descriptions
