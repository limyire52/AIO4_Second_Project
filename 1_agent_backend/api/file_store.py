"""M1 upload storage: opaque IDs and paths confined to the upload directory."""
from __future__ import annotations

import os
import re
import hashlib
import json
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

from fastapi import UploadFile

ROOT = Path(__file__).resolve().parents[2]
ALLOWED_SUFFIXES = {".pdf", ".png", ".jpg", ".jpeg", ".docx", ".xlsx", ".hwpx", ".hwp"}
MAX_BYTES = 20 * 1024 * 1024
FILE_ID = re.compile(r"^[0-9a-f]{32}$")
RETENTION = timedelta(hours=24)


def upload_dir() -> Path:
    target = Path(os.environ.get("M1_UPLOAD_DIR", ROOT / "dev" / "uploads")).resolve()
    target.mkdir(parents=True, exist_ok=True)
    return target


async def save_upload(file: UploadFile) -> tuple[str, Path, str]:
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in ALLOWED_SUFFIXES:
        raise ValueError("PDF·이미지·DOCX·XLSX·HWPX·HWP를 사용하세요. XLS는 XLSX로 저장해 주세요.")
    folder = upload_dir()
    file_id = uuid4().hex
    path = folder / f"{file_id}{suffix}"
    # M1: 응답에는 무작위 토큰을 한 번만 주고 저장소에는 해시만 남긴다.
    token = secrets.token_urlsafe(32)
    metadata = folder / f"{file_id}.meta.json"
    total = 0
    try:
        with path.open("xb") as target:
            while chunk := await file.read(1024 * 1024):
                total += len(chunk)
                if total > MAX_BYTES:
                    raise ValueError("파일 크기는 20MB 이하여야 합니다.")
                target.write(chunk)
        if total == 0:
            raise ValueError("빈 파일은 업로드할 수 없습니다.")
        with metadata.open("x", encoding="utf-8") as target:
            json.dump({"token_hash": hashlib.sha256(token.encode()).hexdigest(),
                       "created_at": datetime.now(timezone.utc).isoformat()}, target)
    except Exception:
        path.unlink(missing_ok=True)
        metadata.unlink(missing_ok=True)
        raise
    return file_id, path, token


def authorized_file(file_id: str, token: str | None) -> Path | None:
    """Uploaded file is accessible only with its token within the retention window."""
    path = resolve_file(file_id)
    if path is None or not token:
        return None
    try:
        metadata = json.loads((upload_dir() / f"{file_id}.meta.json").read_text(encoding="utf-8"))
        created = datetime.fromisoformat(metadata["created_at"])
        if datetime.now(timezone.utc) - created >= RETENTION:
            return None
        actual_hash = hashlib.sha256(token.encode()).hexdigest()
        if not secrets.compare_digest(metadata["token_hash"], actual_hash):
            return None
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return path


def delete_file(file_id: str, token: str | None) -> bool:
    path = authorized_file(file_id, token)
    if path is None:
        return False
    path.unlink()
    (upload_dir() / f"{file_id}.meta.json").unlink(missing_ok=True)
    (upload_dir() / f"{file_id}.extraction.json").unlink(missing_ok=True)
    return True


def cleanup_expired() -> int:
    """Remove only uploads with M1 metadata after their 24-hour retention period."""
    folder = upload_dir()
    count = 0
    # M1: 메타데이터가 있는 파일만 자동 정리해 기존 사용자의 파일을 건드리지 않는다.
    for metadata_path in folder.glob("*.meta.json"):
        file_id = metadata_path.name.removesuffix(".meta.json")
        if not FILE_ID.fullmatch(file_id) or metadata_path.is_symlink():
            continue
        try:
            metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
            expired = datetime.now(timezone.utc) - datetime.fromisoformat(metadata["created_at"]) >= RETENTION
        except (OSError, ValueError, KeyError, TypeError):
            continue
        if expired:
            path = resolve_file(file_id)
            if path is not None:
                path.unlink()
            metadata_path.unlink(missing_ok=True)
            (folder / f"{file_id}.extraction.json").unlink(missing_ok=True)
            count += 1
    return count


def resolve_file(file_id: str) -> Path | None:
    if not FILE_ID.fullmatch(file_id):
        return None
    folder = upload_dir()
    for suffix in ALLOWED_SUFFIXES:
        candidate = folder / f"{file_id}{suffix}"
        if candidate.is_file() and not candidate.is_symlink() and candidate.resolve().parent == folder:
            return candidate
    return None
