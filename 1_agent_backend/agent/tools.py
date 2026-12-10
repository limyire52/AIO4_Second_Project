"""유일한 Tool 등록 창구 — 숫자 시작 폴더(2_, 3_)를 안전하게 로드."""
from __future__ import annotations

import importlib.util
from importlib import import_module
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def _load_module(rel_path: str, module_name: str):
    full_path = PROJECT_ROOT / rel_path
    spec = importlib.util.spec_from_file_location(module_name, full_path)
    if spec is None or spec.loader is None:
        raise ImportError(f"모듈을 찾을 수 없습니다: {full_path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def get_registered_tools() -> dict[str, Any]:
    """M2, M3 모듈의 공개 Tool 함수를 한 곳에서 수집해 반환한다."""
    m2_search = _load_module("2_data_search/search.py", "m2_search")
    m2_fetch = _load_module("2_data_search/fetch.py", "m2_fetch")
    m3_extract = _load_module("3_analytics/extract.py", "m3_extract")
    m3_calc = _load_module("3_analytics/calc.py", "m3_calc")
    m3_templates = _load_module(
                                "3_analytics/template_search.py",
                                "m3_templates",
                            )
    m3_precision = _load_module(
                                "3_analytics/precision.py",
                                "m3_precision",
                            )
    # M1 패키지 모듈은 정상 import해 dataclass가 sys.modules를 참조할 수 있게 한다.
    mapping = import_module("1_agent_backend.agent.term_mapping")
    guidance = import_module("1_agent_backend.agent.reference_guidance")
    knowledge = import_module("1_agent_backend.agent.external_knowledge")
    

    return {
        "search_law_articles": m2_search.search_law_articles,
        "fetch_law_article": m2_fetch.fetch_law_article,
        "search_precedents": m2_fetch.search_precedents,
        "extract_document_facts": m3_extract.extract_document_facts,
        "calculate_labor": m3_calc.calculate_labor,
        "search_standard_templates": (
                        m3_templates.search_standard_templates
                    ),
        "analyze_document_precisely": (
                        m3_precision.analyze_document_precisely
                    ),
        "map_law_issue": mapping.map_law_issue,
        "map_document_facts": mapping.map_document_facts,
        "search_reference_guidance": guidance.search_reference_guidance,
        # M1 전용: 현장어 자료는 로컬에서, MCP는 설치된 경우에만 보충 조회한다.
        "retrieve_workplace_skill": knowledge.retrieve_workplace_skill,
        "lookup_law_with_mcp": knowledge.lookup_law_with_mcp,
    }
