"""On-disk tool library: data/tools/<name>/{tool.py, manifest.json, tests.json, history.jsonl, deps/}. Stdlib only."""
from __future__ import annotations
import json
import os
import shutil
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from ..core.security import SecurityError, safe_join
from .spec import NAME_RE


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ToolStore:
    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()

    # ---- paths
    def tool_dir(self, name: str) -> Path:
        if not NAME_RE.fullmatch(name):
            raise SecurityError(f"Invalid tool name: {name!r}")
        return safe_join(self.root, name)

    def deps_dir(self, name: str) -> Path:
        return self.tool_dir(name) / "deps"

    def exists(self, name: str) -> bool:
        try:
            return (self.tool_dir(name) / "manifest.json").is_file()
        except SecurityError:
            return False

    # ---- read
    def manifest(self, name: str) -> dict:
        return json.loads((self.tool_dir(name) / "manifest.json").read_text(encoding="utf-8"))

    def source(self, name: str) -> str:
        return (self.tool_dir(name) / "tool.py").read_text(encoding="utf-8")

    def tests(self, name: str) -> list[dict]:
        return json.loads((self.tool_dir(name) / "tests.json").read_text(encoding="utf-8"))

    def list(self) -> list[dict]:
        out = []
        for d in sorted(p for p in self.root.iterdir() if p.is_dir()):
            try:
                out.append(self.manifest(d.name))
            except (OSError, ValueError):
                continue
        return out

    def history(self, name: str, limit: int = 20) -> list[dict]:
        f = self.tool_dir(name) / "history.jsonl"
        if not f.is_file():
            return []
        rows = []
        for line in f.read_text(encoding="utf-8").splitlines()[-limit:]:
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
        return rows[::-1]  # newest first

    # ---- write
    def unique_name(self, wanted: str, reserved: set[str]) -> str:
        name, i = wanted, 2
        while name in reserved or self.exists(name):
            suffix = f"_{i}"
            name = wanted[: 40 - len(suffix)] + suffix
            i += 1
        return name

    def create_draft(self, manifest: dict, code: str, tests: list[dict]) -> None:
        with self._lock:
            d = self.tool_dir(manifest["name"])
            if d.exists():
                raise FileExistsError(manifest["name"])
            d.mkdir(parents=True)
            try:
                (d / "tool.py").write_text(code, encoding="utf-8")
                (d / "tests.json").write_text(json.dumps(tests, indent=2), encoding="utf-8")
                full = {"version": 1, "status": "draft", "enabled": False, "origin": "generated", "created_at": _now(),
                        "approved_at": None, "tests_passed": None, "deps_installed": False, **manifest}
                self._write_manifest(manifest["name"], full)
            except BaseException:
                # This directory was created by this call; remove only its incomplete files.
                shutil.rmtree(d, ignore_errors=True)
                raise

    def create_candidate(self, manifest: dict, code: str, tests: list[dict]) -> None:
        """Persist a scanned but unverified tool without making it runnable."""
        with self._lock:
            d = self.tool_dir(manifest["name"])
            if d.exists():
                raise FileExistsError(manifest["name"])
            d.mkdir(parents=True)
            try:
                (d / "tool.py").write_text(code, encoding="utf-8")
                (d / "tests.json").write_text(json.dumps(tests, indent=2), encoding="utf-8")
                full = {**manifest, "version": 1, "status": "verification_candidate", "enabled": False,
                        "origin": "generated", "created_at": _now(), "approved_at": None,
                        "tests_passed": None, "deps_installed": False}
                self._write_manifest(manifest["name"], full)
            except BaseException:
                shutil.rmtree(d, ignore_errors=True)
                raise

    def promote_candidate(self, name: str) -> dict:
        """Promote only a fully verified candidate to the ordinary draft review state."""
        with self._lock:
            m = self.manifest(name)
            if m.get("status") != "verification_candidate":
                raise ValueError("Tool is not a verification candidate")
            if not m.get("tests_passed") or (m.get("dependencies") and not m.get("deps_installed")):
                raise ValueError("Candidate has not passed its complete verification suite")
            m.update(status="draft", enabled=False, approved_at=None)
            self._write_manifest(name, m)
            return m

    def clear_candidate_deps(self, name: str) -> None:
        """Remove only candidate-owned partial package files after a failed install."""
        with self._lock:
            if self.manifest(name).get("status") != "verification_candidate":
                raise ValueError("Refusing to clear dependencies outside a verification candidate")
            shutil.rmtree(self.deps_dir(name), ignore_errors=True)

    def update_candidate(self, name: str, code: str, tests: list[dict], **changes) -> dict:
        """Replace candidate source and tests only while it remains non-runnable."""
        with self._lock:
            m = self.manifest(name)
            if m.get("status") != "verification_candidate":
                raise ValueError("Only a verification candidate can be repaired")
            token = uuid.uuid4().hex
            code_tmp = self.tool_dir(name) / f"tool.py.{token}.tmp"
            tests_tmp = self.tool_dir(name) / f"tests.json.{token}.tmp"
            try:
                code_tmp.write_text(code, encoding="utf-8")
                tests_tmp.write_text(json.dumps(tests, indent=2), encoding="utf-8")
                os.replace(tests_tmp, self.tool_dir(name) / "tests.json")
                os.replace(code_tmp, self.tool_dir(name) / "tool.py")
                m.update(changes)
                self._write_manifest(name, m)
                return m
            finally:
                code_tmp.unlink(missing_ok=True)
                tests_tmp.unlink(missing_ok=True)

    def _write_manifest(self, name: str, data: dict) -> None:
        d = self.tool_dir(name)
        tmp = d / "manifest.json.tmp"
        tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
        os.replace(tmp, d / "manifest.json")

    def update(self, name: str, **changes) -> dict:
        with self._lock:
            m = self.manifest(name)
            m.update(changes)
            self._write_manifest(name, m)
            return m

    def add_history(self, name: str, entry: dict) -> None:
        with self._lock:
            with (self.tool_dir(name) / "history.jsonl").open("a", encoding="utf-8") as f:
                f.write(json.dumps({"ts": _now(), **entry}) + "\n")

    def delete(self, name: str) -> None:
        with self._lock:
            d = self.tool_dir(name)
            if d.parent != self.root:
                raise SecurityError("Refusing to delete outside the tools folder")
            shutil.rmtree(d)

    def now(self) -> str:
        return _now()
