"""M4 화면 ↔ 백엔드 API 클라이언트 골조 (담당: 서민석)."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
import httpx

MOCK_PATH = Path(__file__).resolve().parent / "mock_response.json"


class LaborApiClient:
    """use_mock=True면 백엔드 없이 _job.html 기준 Mock JSON으로 즉시 화면 개발 가능."""

    def __init__(self, base_url: str = "http://localhost:8000", use_mock: bool = True) -> None:
        self.base_url = base_url.rstrip("/")
        self.use_mock = use_mock

    def analyze(self, payload: dict[str, Any]) -> dict[str, Any]:
        if self.use_mock:
            return json.loads(MOCK_PATH.read_text(encoding="utf-8"))

        with httpx.Client(timeout=60.0) as client:
            response = client.post(
                f"{self.base_url}/v1/analyze",
                json=payload,
            )
            response.raise_for_status()
            return response.json()

    def continue_analyze(self, session_id: str, answer: str) -> dict[str, Any]:
        """추가 확인 답변을 기존 분석 세션에 보내고 분석을 이어간다."""
        if self.use_mock:
            return json.loads(MOCK_PATH.read_text(encoding="utf-8"))
        with httpx.Client(timeout=60.0) as client:
            response = client.post(
                f"{self.base_url}/v1/analyze/{session_id}/continue",
                json={"answer": answer},
            )
            response.raise_for_status()
            return response.json()

    def search_laws(self, query: str, reference_date: str = "2026-12-01") -> dict[str, Any]:
        with httpx.Client(timeout=15.0) as client:
            resp = client.get(
                f"{self.base_url}/v1/laws/search",
                params={"q": query, "reference_date": reference_date},
            )
            resp.raise_for_status()
            return resp.json()

    def upload_file(self, path: str) -> dict[str, Any]:
        with httpx.Client(timeout=60.0) as client:
            with open(path, "rb") as source:
                response = client.post(
                    f"{self.base_url}/v1/files",
                    files={"file": (Path(path).name, source)},
                )
            response.raise_for_status()
            return response.json()   

    def create_review(
            self,
            payload: dict[str, Any],
            review_key: str,
        ) -> dict[str, Any]:
            with httpx.Client(timeout=30.0) as client:
                response = client.post(
                    f"{self.base_url}/v1/reviews",
                    json=payload,
                    headers={"X-M1-Review-Key": review_key},
                )
                response.raise_for_status()
                return response.json()    


            
