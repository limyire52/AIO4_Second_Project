"""Short-lived, file-bound cache for masked M3 extraction results."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from .file_store import FILE_ID, upload_dir

# Design reference (no copied code): https://github.com/langchain-ai/langgraph (MIT).
# Cache only M3 output, never raw document text; access is still checked by M1.
def _digest(path: Path) -> str:
    value = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def _cache_path(file_id: str) -> Path:
    if not FILE_ID.fullmatch(file_id):
        raise ValueError("Invalid file ID")
    return upload_dir() / f"{file_id}.extraction.json"


def save_extraction(file_id: str, path: Path, result: dict) -> None:
    if result.get("status") not in {"success", "empty"} or not result.get("data", {}).get("masked"):
        return
    target = _cache_path(file_id)
    temporary = target.with_suffix(".tmp")
    try:
        with temporary.open("w", encoding="utf-8") as stream:
            json.dump({"sha256": _digest(path), "result": result}, stream, ensure_ascii=False)
        os.replace(temporary, target)
    finally:
        temporary.unlink(missing_ok=True)


def load_extraction(file_id: str, path: Path) -> dict | None:
    try:
        entry = json.loads(_cache_path(file_id).read_text(encoding="utf-8"))
        result = entry["result"]
        if entry["sha256"] == _digest(path) and result.get("data", {}).get("masked"):
            return result
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def delete_extraction(file_id: str) -> None:
    _cache_path(file_id).unlink(missing_ok=True)
