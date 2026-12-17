"""Built-in agent tools. Stdlib only. Phase 3 ships read-only tools; every path goes through safe_join().

Tools that create, change or run things arrive in Phases 4-5 together with an approval workflow.
"""
from __future__ import annotations
import fnmatch
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Callable
from ..core.security import SecurityError, safe_join
from ..files.extract import extract, kind_of, sniff

MAX_READ_BYTES = 64 * 1024
MAX_LIST = 200
MAX_FIND = 100
MAX_WALK = 5000
SKIP_DIRS = {".git", "node_modules", "__pycache__", ".venv", "venv"}


@dataclass(frozen=True)
class ToolResult:
    ok: bool
    summary: str
    output: str = ""


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    risk: str                      # "read" today; "write"/"exec" will require approval
    params: dict[str, str]         # parameter name -> description (all optional strings)
    run: Callable[[dict, Path], ToolResult]
    required: tuple[str, ...] = ()  # parameters a plan step must supply before the tool is worth calling

    def validate(self, args: dict) -> tuple[dict, str | None]:
        clean: dict[str, str] = {}
        for key in self.params:
            v = args.get(key)
            if v is None or v == "":
                continue
            if not isinstance(v, str) or len(v) > 260 or "\x00" in v:
                return {}, f"Invalid value for '{key}'"
            clean[key] = v.strip()
        return clean, None

    def execute(self, args: dict, root: Path) -> ToolResult:
        clean, err = self.validate(args)
        if err:
            return ToolResult(False, err)
        try:
            return self.run(clean, root)
        except SecurityError as e:
            return ToolResult(False, f"Blocked: {e}")
        except OSError as e:
            return ToolResult(False, f"File error: {e.strerror or e}")


def list_entries(root: Path, rel: str = ".") -> list[dict]:
    """Structured listing for the UI. Raises SecurityError (bad path) or FileNotFoundError / NotADirectoryError."""
    target = safe_join(root, rel or ".")
    if not target.exists():
        raise FileNotFoundError(rel)
    if not target.is_dir():
        raise NotADirectoryError(rel)
    out = []
    for p in sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))[:MAX_LIST]:
        if p.is_symlink():
            continue  # links could point outside the workspace; never shown
        try:
            out.append({"name": p.name, "kind": "dir" if p.is_dir() else "file", "size": None if p.is_dir() else p.stat().st_size})
        except OSError:
            continue
    return out


def _list_files(args: dict, root: Path) -> ToolResult:
    rel = args.get("path") or "."
    target = safe_join(root, rel)
    if not target.exists():
        return ToolResult(False, f"Folder not found: {rel}")
    if not target.is_dir():
        return ToolResult(False, f"Not a folder: {rel}")
    entries = sorted(target.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
    lines = []
    for p in entries[:MAX_LIST]:
        if p.is_symlink():
            lines.append(f"{p.name}  (symlink)")
        elif p.is_dir():
            lines.append(f"{p.name}/")
        else:
            try:
                lines.append(f"{p.name}  ({p.stat().st_size} bytes)")
            except OSError:
                lines.append(p.name)
    more = " (showing the first %d)" % MAX_LIST if len(entries) > MAX_LIST else ""
    return ToolResult(True, f"Listed {len(entries)} item(s) in {rel}{more}", "\n".join(lines) or "(empty folder)")


def _read_file(args: dict, root: Path) -> ToolResult:
    rel = args.get("path")
    if not rel:
        return ToolResult(False, "read_file needs a 'path'")
    target = safe_join(root, rel)
    if not target.exists():
        return ToolResult(False, f"File not found: {rel}")
    if not target.is_file():
        return ToolResult(False, f"Not a file: {rel}")
    kind = kind_of(target.name)
    if kind in ("pdf", "docx", "xlsx", "csv", "json", "image"):   # documents are read by the guarded extractor, never in this process
        if not sniff(target, kind):
            return ToolResult(False, f"{rel} does not look like a real {kind} file")
        r = extract(target, kind=kind, timeout=30)
        if not r.ok:
            return ToolResult(False, f"Could not read {rel}: {r.error}")
        return ToolResult(True, f"Read {rel} ({r.summary})", r.text + ("\n[shortened]" if r.truncated else ""))
    with target.open("rb") as f:
        data = f.read(MAX_READ_BYTES + 1)
    if b"\x00" in data[:8192]:
        return ToolResult(False, f"{rel} looks like a binary file, which cannot be read as text")
    truncated = len(data) > MAX_READ_BYTES
    text = data[:MAX_READ_BYTES].decode("utf-8", errors="replace")
    if truncated:
        text += "\n[truncated: file is larger than 64 KB]"
    return ToolResult(True, f"Read {rel} ({target.stat().st_size} bytes)", text)


def _find_files(args: dict, root: Path) -> ToolResult:
    pattern = args.get("pattern")
    if not pattern:
        return ToolResult(False, "find_files needs a 'pattern'")
    root = root.resolve()
    base = safe_join(root, args.get("path") or ".")
    if not base.is_dir():
        return ToolResult(False, f"Folder not found: {args.get('path') or '.'}")
    pat = pattern.lower()
    if not any(c in pat for c in "*?["):
        pat = f"*{pat}*"
    hits: list[str] = []
    visited = 0
    for dirpath, dirnames, filenames in os.walk(base):  # followlinks stays False
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            visited += 1
            if visited > MAX_WALK:
                break
            if fnmatch.fnmatch(fn.lower(), pat):
                hits.append(Path(dirpath, fn).relative_to(root).as_posix())
        if visited > MAX_WALK:
            break
    hits.sort()
    shown = hits[:MAX_FIND]
    more = f" (showing the first {MAX_FIND})" if len(hits) > MAX_FIND else ""
    return ToolResult(True, f"Found {len(hits)} file(s) matching {pattern}{more}", "\n".join(shown) or "(no matches)")


_TOOLS = [
    Tool("list_files", "List the files and folders inside a workspace folder.", "read",
         {"path": "Folder relative to the workspace (default: the workspace root)"}, _list_files),
    Tool("read_file", "Read a text file from the workspace.", "read",
         {"path": "File path relative to the workspace"}, _read_file, required=("path",)),
    Tool("find_files", "Find files in the workspace by name pattern such as *.py or notes.", "read",
         {"pattern": "File name pattern", "path": "Folder to search (default: the workspace root)"}, _find_files, required=("pattern",)),
]


def get_registry() -> dict[str, Tool]:
    return {t.name: t for t in _TOOLS}
