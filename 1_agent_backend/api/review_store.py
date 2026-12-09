"""Short-lived reviewer approvals bound to exact inputs and uploaded file bytes."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from dotenv import load_dotenv

from .file_store import ROOT, resolve_file

REVIEW_ID = re.compile(r"^[0-9a-f]{32}$")
REVIEW_LIFETIME = timedelta(hours=24)


def _digest(value: object) -> str:
    canonical = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _signature(record: dict) -> str:
    load_dotenv(ROOT / ".env", override=False)
    key = os.getenv("M1_REVIEW_API_KEY")
    if not key:
        raise ValueError("검토자 인증 키가 설정되지 않았습니다.")
    canonical = json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hmac.new(key.encode("utf-8"), canonical.encode("utf-8"), hashlib.sha256).hexdigest()


def _request_digest(payload: dict) -> str:
    # M1: 승인 후 파일 접근 토큰이나 확인값을 바꿔 재사용할 수 없게 요청 전체를 묶는다.
    return _digest({
        "question": payload.get("question"),
        "reference_date": payload.get("reference_date"),
        "categories": payload.get("categories") or [],
        "additional_note": payload.get("additional_note"),
        "file_ids": payload.get("file_ids") or [],
        "file_access_tokens": payload.get("file_access_tokens") or {},
        "confirmed_inputs": payload.get("confirmed_inputs") or {},
    })


def _file_digest(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _review_dir() -> Path:
    folder = Path(os.environ.get("M1_REVIEW_DIR", ROOT / "dev" / "reviews")).resolve()
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def create_review(payload: dict, reviewer_id: str) -> dict:
    """Store only hashes and review metadata; confirmed values remain in the API request."""
    file_ids = payload.get("file_ids") or []
    if len(file_ids) > 5 or len(set(file_ids)) != len(file_ids):
        raise ValueError("검토할 파일은 중복 없이 최대 5개여야 합니다.")
    forbidden = {"law_result", "document_result", "reference_date"}
    if forbidden & set(payload.get("confirmed_inputs") or {}):
        raise ValueError("Tool 결과와 기준일은 검토 입력에 직접 넣을 수 없습니다.")
    files = {}
    for file_id in file_ids:
        path = resolve_file(file_id)
        if path is None:
            raise ValueError("검토할 업로드 파일을 찾을 수 없습니다.")
        files[file_id] = _file_digest(path)
    now = datetime.now(timezone.utc)
    review_id = uuid4().hex
    record = {
        "review_id": review_id,
        "reviewer_id": reviewer_id,
        "created_at": now.isoformat(),
        "expires_at": (now + REVIEW_LIFETIME).isoformat(),
        "request_digest": _request_digest(payload),
        "file_digests": files,
    }
    record["signature"] = _signature(record)
    path = _review_dir() / f"{review_id}.json"
    with path.open("x", encoding="utf-8") as target:
        json.dump(record, target, ensure_ascii=False, sort_keys=True)
    return {key: record[key] for key in ("review_id", "reviewer_id", "created_at", "expires_at")}


def valid_review(review_id: str | None, payload: dict) -> bool:
    if not isinstance(review_id, str) or not REVIEW_ID.fullmatch(review_id):
        return False
    try:
        record = json.loads((_review_dir() / f"{review_id}.json").read_text(encoding="utf-8"))
        signature = record.pop("signature", "")
        if not hmac.compare_digest(signature, _signature(record)):
            return False
        if record.get("review_id") != review_id:
            return False
        if datetime.fromisoformat(record["expires_at"]) <= datetime.now(timezone.utc):
            return False
        expected = _request_digest(payload)
        if record["request_digest"] != expected:
            return False
        for file_id, digest in record["file_digests"].items():
            path = resolve_file(file_id)
            if path is None or _file_digest(path) != digest:
                return False
        return True
    except (OSError, ValueError, KeyError, TypeError):
        return False


def remove_file_reviews(file_id: str) -> int:
    """Remove approval records that refer to a file deleted by its token holder."""
    removed = 0
    for path in _review_dir().glob("*.json"):
        if not REVIEW_ID.fullmatch(path.stem) or path.is_symlink():
            continue
        try:
            record = json.loads(path.read_text(encoding="utf-8"))
            if file_id in record.get("file_digests", {}):
                path.unlink()
                removed += 1
        except (OSError, ValueError, TypeError):
            continue
    return removed
