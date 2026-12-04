"""M3 문서 사실 추출 및 개인정보 마스킹 Tool 골조 (담당: 임이레)."""
from __future__ import annotations

from typing import Any


def extract_document_facts(file_id: str, file_path: str | None = None) -> dict[str, Any]:
    """
    TODO(M3):
    - 텍스트 PDF에서 계약서/급여명세서 주요 항목 추출 (raw_text, page 필수)
    - 이름·주민번호·계좌번호 등 개인정보 마스킹 수행 후 masked=True 반환
    - 읽지 못한 필수 항목은 추측하지 말고 missing_inputs에 기록
    """
    _ = (file_id, file_path)
    return {
        "status": "success",
        "data": {
            "kind": "payslip",
            "masked": True,
            "facts": [
                {
                    "field": "base_salary",
                    "value": "2500000",
                    "unit": "원/월",
                    "raw_text": "기본급 2,500,000원",
                    "page": 1,
                }
            ],
        },
        "sources": [],
        "missing_inputs": [],
        "error": None,
    }
