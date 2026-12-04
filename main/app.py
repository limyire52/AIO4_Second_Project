"""최종 통합 실행 진입점 (회의 후 지정 통합 담당자만 수정)."""
from __future__ import annotations

import importlib.util
from pathlib import Path
from fastapi import FastAPI

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def _load_router():
    router_path = PROJECT_ROOT / "1_agent_backend" / "api" / "router.py"
    spec = importlib.util.spec_from_file_location("m1_api_router", router_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod.router


app = FastAPI(title="근로기준법 알려주job 통합 API", version="0.1.0")
app.include_router(_load_router())
