"""FastAPI 라우터 골조 — 루트 README.md의 API 계약 기준."""
from __future__ import annotations

import importlib.util
from pathlib import Path
from fastapi import APIRouter, File, UploadFile

# 숫자 폴더 내부 상대 경로로 스키마/그래프 로드
_M1_ROOT = Path(__file__).resolve().parents[1]


def _local_import(rel_path: str, name: str):
    spec = importlib.util.spec_from_file_location(name, _M1_ROOT / rel_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


contracts = _local_import("schemas/contracts.py", "m1_contracts")
graph = _local_import("agent/graph.py", "m1_graph")
tools_mod = _local_import("agent/tools.py", "m1_tools")

router = APIRouter()


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "version": "0.1.0"}


@router.post("/v1/files", response_model=contracts.FileUploadResponse)
async def upload_file(file: UploadFile = File(...)):
    """TODO(M1+M3): 임시 파일 저장, file_id 발급, M3 형식·마스킹 검사 연동."""
    return contracts.FileUploadResponse(
        status="success",
        file_id="f_mock_001",
        filename=file.filename or "uploaded.pdf",
        kind="payslip",
        pages=1,
        masked=True,
    )


@router.post("/v1/analyze", response_model=contracts.AnalyzeResponse)
def analyze(req: contracts.AnalyzeRequest):
    """P1~P3 핵심 분석 엔드포인트."""
    result = graph.run_agent(req.model_dump())
    return contracts.AnalyzeResponse(**result)


@router.get("/v1/laws/search")
def search_laws(q: str, reference_date: str = "2026-12-01"):
    """P4 법조항 직접 검색 엔드포인트."""
    tools = tools_mod.get_registered_tools()
    return tools["search_law_articles"](issue=q, reference_date=reference_date)


@router.get("/v1/precedents")
def search_precedents(q: str, limit: int = 5):
    """P4 관련 판례·사례 조회 엔드포인트."""
    tools = tools_mod.get_registered_tools()
    return tools["search_precedents"](query=q, limit=limit)
