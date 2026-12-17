"""Uploaded files. Stored in <workspace>/uploads/<id>-<safe name> (so the agent's file tools can see them too); details in
<data>/uploads/<id>.json. All names and ids are validated; nothing is ever written outside these folders. Stdlib only."""
from __future__ import annotations
import hashlib
import json
import os
import re
import shutil
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

from ..core.security import safe_join

ID_RE = re.compile(r"^[a-f0-9]{12}$")
MAX_FILE_BYTES = 25_000_000
MAX_FILES = 200
MAX_TOTAL_BYTES = 500_000_000
_WIN_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}


class UploadError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


def sanitize_name(name: str) -> str:
    """A safe display and storage name: no folders, no control or odd characters, no reserved Windows names."""
    base = re.split(r"[\\/]", name or "")[-1]
    base = re.sub(r"[\x00-\x1f]", "", base)
    base = re.sub(r"[^A-Za-z0-9._() -]", "_", base).strip(" .")
    stem, ext = os.path.splitext(base)
    if not stem:
        stem = "file"
    if stem.split(".")[0].upper() in _WIN_RESERVED:
        stem = "_" + stem
    return (stem[: 80 - len(ext)] + ext)[:80]


class UploadStore:
    def __init__(self, files_root: Path, meta_root: Path, max_file_bytes: int = MAX_FILE_BYTES, max_files: int = MAX_FILES, max_total_bytes: int = MAX_TOTAL_BYTES):
        self.files_root, self.meta_root = files_root.resolve(), meta_root.resolve()
        self.files_root.mkdir(parents=True, exist_ok=True)
        self.meta_root.mkdir(parents=True, exist_ok=True)
        self.max_file_bytes, self.max_files, self.max_total_bytes = max_file_bytes, max_files, max_total_bytes
        self._lock = threading.RLock()

    def _meta_path(self, upload_id: str) -> Path:
        if not ID_RE.fullmatch(upload_id):
            raise UploadError(404, "Unknown file")
        return safe_join(self.meta_root, f"{upload_id}.json")

    def save_stream(self, name: str, chunks: Iterable[bytes]) -> tuple[str, Path, int, str]:
        """Write the upload to disk, enforcing the size limits as it streams. Returns (id, path, size, sha256)."""
        with self._lock:
            metas = self.list()
            if len(metas) >= self.max_files:
                raise UploadError(409, f"The upload limit of {self.max_files} files is reached. Delete some files first.")
            used = sum(m.get("size", 0) for m in metas)
        upload_id = uuid.uuid4().hex[:12]
        safe = sanitize_name(name)
        path = safe_join(self.files_root, f"{upload_id}-{safe}")
        size, h = 0, hashlib.sha256()
        try:
            with path.open("xb") as f:
                for chunk in chunks:
                    size += len(chunk)
                    if size > self.max_file_bytes:
                        raise UploadError(413, f"The file is larger than the {self.max_file_bytes // 1_000_000} MB limit")
                    if used + size > self.max_total_bytes:
                        raise UploadError(409, "Uploads would exceed the storage limit. Delete some files first.")
                    h.update(chunk)
                    f.write(chunk)
        except BaseException:
            path.unlink(missing_ok=True)
            raise
        return upload_id, path, size, h.hexdigest()

    def finalize(self, upload_id: str, meta: dict) -> dict:
        with self._lock:
            full = {"id": upload_id, "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), **meta}
            self._meta_path(upload_id).write_text(json.dumps(full), encoding="utf-8")
            return full

    def get(self, upload_id: str) -> dict:
        p = self._meta_path(upload_id)
        if not p.is_file():
            raise UploadError(404, "Unknown file")
        return json.loads(p.read_text(encoding="utf-8"))

    def path_of(self, meta: dict) -> Path:
        return safe_join(self.files_root, meta["stored"])

    def list(self) -> list[dict]:
        out = []
        for p in sorted(self.meta_root.glob("*.json")):
            try:
                out.append(json.loads(p.read_text(encoding="utf-8")))
            except (OSError, ValueError):
                continue
        return sorted(out, key=lambda m: m.get("created_at", ""), reverse=True)

    def delete(self, upload_id: str) -> None:
        with self._lock:
            meta = self.get(upload_id)
            self.path_of(meta).unlink(missing_ok=True)
            self._meta_path(upload_id).unlink(missing_ok=True)

    def discard(self, upload_id: str, path: Path) -> None:
        """Remove a file that was saved but then rejected (before it was finalized)."""
        path.unlink(missing_ok=True)
        self._meta_path(upload_id).unlink(missing_ok=True)

    def clear(self) -> int:
        with self._lock:
            n = 0
            for m in self.list():
                try:
                    self.delete(m["id"])
                    n += 1
                except (UploadError, OSError):
                    continue
            for p in self.files_root.iterdir():   # stray files from interrupted uploads
                if p.is_file() and not p.is_symlink():
                    p.unlink(missing_ok=True)
            return n
