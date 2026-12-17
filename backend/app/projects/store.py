"""Project library. Files live in <workspace>/projects/<name>/ (what the agent and the user see);
metadata and history live in <data>/projects/<name>/ (outside the workspace, so project code cannot touch them)."""
from __future__ import annotations
import hashlib
import json
import os
import shutil
import threading
from datetime import datetime, timezone
from pathlib import Path

from ..core.security import SecurityError, safe_join, safe_write
from .spec import NAME_RE

MAX_TRACKED = 200
SKIP_DIRS = {"__pycache__", ".git", "node_modules", ".venv"}
MAX_VIEW_BYTES = 200_000
KEEP_BACKUPS = 10


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ProjectStore:
    def __init__(self, files_root: Path, meta_root: Path):
        self.files_root, self.meta_root = files_root.resolve(), meta_root.resolve()
        self.files_root.mkdir(parents=True, exist_ok=True)
        self.meta_root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    def project_dir(self, name: str) -> Path:
        if not NAME_RE.fullmatch(name):
            raise SecurityError(f"Invalid project name: {name!r}")
        return safe_join(self.files_root, name)

    def meta_dir(self, name: str) -> Path:
        if not NAME_RE.fullmatch(name):
            raise SecurityError(f"Invalid project name: {name!r}")
        return safe_join(self.meta_root, name)

    def exists(self, name: str) -> bool:
        try:
            return (self.meta_dir(name) / "manifest.json").is_file() and self.project_dir(name).is_dir()
        except SecurityError:
            return False

    def unique_name(self, wanted: str) -> str:
        name, i = wanted, 2
        while self.project_dir(name).exists() or self.meta_dir(name).exists():
            suffix = f"-{i}"
            name = wanted[: 40 - len(suffix)].rstrip("-") + suffix
            i += 1
        return name

    # ---- create / write
    def create(self, name: str, *, description: str, kind: str, request: str, model: str, files: list[dict]) -> dict:
        with self._lock:
            pdir, mdir = self.project_dir(name), self.meta_dir(name)
            if pdir.exists() or mdir.exists():
                raise FileExistsError(name)
            pdir.mkdir(parents=True)
            mdir.mkdir(parents=True)
            manifest = {"name": name, "description": description, "kind": kind, "request": request[:500], "model": model,
                        "entry": None, "files": [{"path": f["path"], "purpose": f.get("purpose", ""), "size": 0, "sha256": ""} for f in files],
                        "status": "unchecked", "created_at": _now(), "last_checked": None, "repairs": 0}
            self._write_manifest(name, manifest)
            return manifest

    def write_file(self, name: str, rel: str, content: str, *, overwrite: bool = False) -> None:
        """Write one project file. Confined to the project folder; refuses to overwrite unless told to."""
        safe_write(self.project_dir(name), rel, content.encode("utf-8"), overwrite=overwrite)

    def _write_manifest(self, name: str, data: dict) -> None:
        d = self.meta_dir(name)
        tmp = d / "manifest.json.tmp"
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, d / "manifest.json")

    def update(self, name: str, **changes) -> dict:
        with self._lock:
            m = self.manifest(name)
            m.update(changes)
            self._write_manifest(name, m)
            return m

    def refresh_files(self, name: str) -> dict:
        """Re-read the project folder so the manifest matches what is really on disk (sizes, hashes, new files)."""
        with self._lock:
            m = self.manifest(name)
            purposes = {f["path"]: f.get("purpose", "") for f in m["files"]}
            root = self.project_dir(name)
            found: list[dict] = []
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS and not Path(dirpath, d).is_symlink())
                for fn in sorted(filenames):
                    p = Path(dirpath, fn)
                    if p.is_symlink() or fn.endswith(".pyc"):
                        continue
                    rel = p.relative_to(root).as_posix()
                    data = p.read_bytes()
                    found.append({"path": rel, "purpose": purposes.get(rel, ""), "size": len(data), "sha256": hashlib.sha256(data).hexdigest()})
                    if len(found) >= MAX_TRACKED:
                        break
            m["files"] = found
            self._write_manifest(name, m)
            return m

    # ---- read
    def manifest(self, name: str) -> dict:
        return json.loads((self.meta_dir(name) / "manifest.json").read_text(encoding="utf-8"))

    def list(self) -> list[dict]:
        out = []
        for d in sorted(p for p in self.meta_root.iterdir() if p.is_dir()):
            try:
                if self.project_dir(d.name).is_dir():
                    out.append(self.manifest(d.name))
            except (OSError, ValueError, SecurityError):
                continue
        return sorted(out, key=lambda m: m.get("created_at", ""), reverse=True)

    def read_file(self, name: str, rel: str) -> tuple[str, bool]:
        target = safe_join(self.project_dir(name), rel)
        if not target.is_file():
            raise FileNotFoundError(rel)
        data = target.read_bytes()
        if b"\x00" in data[:8192]:
            raise ValueError("binary file")
        return data[:MAX_VIEW_BYTES].decode("utf-8", errors="replace"), len(data) > MAX_VIEW_BYTES

    def history(self, name: str, limit: int = 30) -> list[dict]:
        f = self.meta_dir(name) / "history.jsonl"
        if not f.is_file():
            return []
        rows = []
        for line in f.read_text(encoding="utf-8").splitlines()[-limit:]:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
        return rows[::-1]

    def add_history(self, name: str, entry: dict) -> None:
        with self._lock:
            with (self.meta_dir(name) / "history.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps({"ts": _now(), **entry}) + "\n")

    def delete(self, name: str) -> None:
        with self._lock:
            for d, root in ((self.project_dir(name), self.files_root), (self.meta_dir(name), self.meta_root)):
                if d.parent != root:
                    raise SecurityError("Refusing to delete outside the projects folder")
                if d.exists():
                    shutil.rmtree(d)

    # ---- backups: every modification keeps the previous version, outside the workspace, so it can always be undone
    def backup_files(self, name: str, paths: list[str]) -> str:
        """Copy the given project files into a new backup and return its id (prunes the oldest backups)."""
        with self._lock:
            bid = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S-%f")
            root = self.meta_dir(name) / "backups"
            dest = root / bid
            dest.mkdir(parents=True)
            for rel in paths:
                src = safe_join(self.project_dir(name), rel)
                if src.is_file() and not src.is_symlink():
                    safe_write(dest, rel, src.read_bytes(), overwrite=True)
            for old in sorted(d for d in root.iterdir() if d.is_dir())[:-KEEP_BACKUPS]:
                shutil.rmtree(old, ignore_errors=True)
            return bid

    def restore_backup(self, name: str, backup_id: str, remove: list[str]) -> list[str]:
        """Put a backup's files back (overwriting) and delete files that were added after it. Returns restored paths."""
        with self._lock:
            src_root = safe_join(self.meta_dir(name) / "backups", backup_id)
            restored: list[str] = []
            for p in sorted(src_root.rglob("*")):
                if p.is_file():
                    rel = p.relative_to(src_root).as_posix()
                    safe_write(self.project_dir(name), rel, p.read_bytes(), overwrite=True)
                    restored.append(rel)
            for rel in remove:
                target = safe_join(self.project_dir(name), rel)
                if target.is_file() and not target.is_symlink():
                    target.unlink()
            return restored

    def now(self) -> str:
        return _now()
