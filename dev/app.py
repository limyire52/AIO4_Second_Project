"""M4 웹 화면과 M1 Agent API를 같은 서버에서 제공하는 통합 진입점."""
from __future__ import annotations

from importlib import import_module
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parents[1]
WEB_DIR = ROOT / "4_frontend" / "web"

if not (WEB_DIR / "index.html").is_file():
    raise RuntimeError(f"M4 웹 화면을 찾을 수 없습니다: {WEB_DIR}")

app = FastAPI(title="근로기준법.zip 통합 API", version="0.1.0")
# M1이 M2 법령 Tool과 M3 문서 Tool을 호출하는 API를 먼저 등록한다.
app.include_router(import_module("1_agent_backend.api.router").router)


@app.get("/", include_in_schema=False)
def home() -> RedirectResponse:
    """한 서버에서 M4 화면을 열고 상대 경로 /v1/* API를 호출한다."""
    return RedirectResponse(url="/ui/")


# StaticFiles는 /ui/ 아래에만 붙여 /v1/* API 경로를 가리지 않는다.
app.mount("/ui", StaticFiles(directory=WEB_DIR, html=True), name="ui")
