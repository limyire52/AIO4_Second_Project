"""최종 통합 실행 진입점 (회의 후 지정 통합 담당자만 수정)."""
from __future__ import annotations

from importlib import import_module
from fastapi import FastAPI

app = FastAPI(title="근로기준법.zip 통합 API", version="0.1.0")
app.include_router(import_module("1_agent_backend.api.router").router)
