"""Project plans and the file-block format models use to emit files. Stdlib only."""
from __future__ import annotations
import re
from dataclasses import dataclass, field
from typing import Any

NAME_RE = re.compile(r"^[a-z][a-z0-9-]{1,38}[a-z0-9]$")
PATH_CHARS = re.compile(r"^[A-Za-z0-9._/-]+$")
KIND_EXT = {
    "web": {".html", ".css", ".js", ".json", ".svg", ".md", ".txt"},
    "python": {".py", ".txt", ".md", ".json", ".csv"},
}
MAX_FILES = 8
MAX_FILE_CHARS = 60_000
MAX_TOTAL_CHARS = 200_000


@dataclass
class ProjectPlan:
    name: str
    description: str
    kind: str
    files: list[dict] = field(default_factory=list)   # [{"path", "purpose"}]

    @property
    def paths(self) -> list[str]:
        return [f["path"] for f in self.files]

    @property
    def entry(self) -> str:
        if self.kind == "web":
            return "index.html"
        mods = [p for p in self.paths if p.endswith(".py") and not is_test_file(p)]
        return "main.py" if "main.py" in mods else mods[0]


def is_test_file(path: str) -> bool:
    return "/" not in path and path.startswith("test_") and path.endswith(".py")


def ext_of(path: str) -> str:
    i = path.rfind(".")
    return path[i:].lower() if i > path.rfind("/") else ""


def normalize_path(p: Any) -> str | None:
    """A clean relative path or None. Rejects absolute paths, drive letters, '..', odd characters."""
    if not isinstance(p, str):
        return None
    p = p.strip().replace("\\", "/")
    while p.startswith("./"):
        p = p[2:]
    if not p or len(p) > 100 or not PATH_CHARS.fullmatch(p) or p.startswith("/") or ":" in p:
        return None
    if any(part in ("", ".", "..") or part.startswith(".") for part in p.split("/")):
        return None
    return p


PLAN_SCHEMA: dict = {
    "type": "object",
    "properties": {
        "name": {"type": "string"},
        "description": {"type": "string"},
        "kind": {"type": "string", "enum": ["web", "python"]},
        "files": {"type": "array", "maxItems": MAX_FILES, "items": {"type": "object", "properties": {
            "path": {"type": "string"}, "purpose": {"type": "string"}}, "required": ["path", "purpose"]}},
    },
    "required": ["name", "description", "kind", "files"],
}


def validate_plan(obj: Any) -> tuple[ProjectPlan | None, list[str]]:
    errs: list[str] = []
    if not isinstance(obj, dict):
        return None, ["The plan was not a JSON object"]
    name = str(obj.get("name") or "").strip().lower().replace("_", "-").replace(" ", "-")
    if not NAME_RE.fullmatch(name):
        errs.append("name must be lowercase letters, digits and hyphens, 3-40 characters, starting with a letter")
    kind = obj.get("kind")
    if kind not in KIND_EXT:
        errs.append('kind must be "web" or "python"')
        kind = None
    desc = str(obj.get("description") or "").strip()
    if not desc:
        errs.append("description is required")
    files: list[dict] = []
    raw_files = obj.get("files")
    if not isinstance(raw_files, list) or not 1 <= len(raw_files) <= MAX_FILES:
        errs.append(f"files must list 1 to {MAX_FILES} files")
    elif kind:
        seen: set[str] = set()
        for f in raw_files:
            path = normalize_path(f.get("path") if isinstance(f, dict) else None)
            if path is None:
                errs.append(f"invalid file path {f!r}")
            elif ext_of(path) not in KIND_EXT[kind]:
                errs.append(f"{path}: a {kind} project may only contain {', '.join(sorted(KIND_EXT[kind]))} files")
            elif path in seen:
                errs.append(f"duplicate file {path}")
            else:
                seen.add(path)
                files.append({"path": path, "purpose": str(f.get("purpose") or "")[:200]})
        if kind == "web" and "index.html" not in seen:
            errs.append("a web project needs an index.html")
        if kind == "python":
            py = [p for p in seen if p.endswith(".py")]
            if any("/" in p for p in py):
                errs.append("put all .py files in the project root (no sub-folders)")
            if not any(not is_test_file(p) for p in py):
                errs.append("a python project needs a main program such as main.py")
            if not any(is_test_file(p) for p in py):
                errs.append("a python project needs unit tests in a root-level file named test_*.py")
    if errs or kind is None:
        return None, errs
    return ProjectPlan(name, desc[:300], kind, files), []


@dataclass
class ParsedFiles:
    files: dict[str, str] = field(default_factory=dict)
    incomplete: str | None = None        # path of a file whose output was cut off
    ignored: list[str] = field(default_factory=list)


_HEADER = re.compile(r"^\s*=== FILE:\s*(.+?)\s*===\s*$")
_END = re.compile(r"^\s*=== END ===\s*$")


def _strip_fence(lines: list[str]) -> list[str]:
    body = list(lines)
    while body and not body[0].strip():
        body.pop(0)
    while body and not body[-1].strip():
        body.pop()
    if len(body) >= 2 and body[0].lstrip().startswith("```") and body[-1].strip() == "```":
        return body[1:-1]
    return body


def parse_file_blocks(text: str) -> ParsedFiles:
    """Parse '=== FILE: path === ... === END ===' blocks. Lenient: a new header also ends the previous file."""
    out = ParsedFiles()
    cur: str | None = None
    cur_bad = False
    buf: list[str] = []

    def finish(complete: bool) -> None:
        nonlocal cur, buf, cur_bad
        if cur is not None and not cur_bad:
            if complete:
                out.files[cur] = "\n".join(_strip_fence(buf)) + "\n"
            else:
                out.incomplete = cur
        cur, buf, cur_bad = None, [], False

    for line in text.splitlines():
        m = _HEADER.match(line)
        if m:
            finish(True if cur is not None else False)
            raw = m.group(1)
            cur = normalize_path(raw)
            cur_bad = cur is None
            if cur_bad:
                out.ignored.append(raw)
            continue
        if cur is None and not cur_bad:
            continue
        if _END.match(line):
            finish(True)
            continue
        buf.append(line)
    if cur is not None and not cur_bad:
        out.incomplete = cur
    return out
