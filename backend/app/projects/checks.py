"""Static checks for generated projects. Stdlib only. The checks never execute generated code
(Node is only asked to PARSE JavaScript with --check)."""
from __future__ import annotations
import ast
import posixpath
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path

from ..toolkit.scan import scan_code


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""
    warn: bool = False

    def public(self) -> dict:
        return {"name": self.name, "ok": self.ok, "detail": self.detail, "warn": self.warn}


def check_python(project_dir: Path, paths: list[str]) -> list[Check]:
    out: list[Check] = []
    local = frozenset(Path(p).stem for p in paths if p.endswith(".py"))  # the project's own modules are not third-party
    for p in paths:
        if not p.endswith(".py"):
            continue
        code = (project_dir / p).read_text(encoding="utf-8", errors="replace")
        try:
            ast.parse(code)
        except SyntaxError as e:
            out.append(Check(f"{p}: syntax", False, f"line {e.lineno}: {e.msg}"))
            continue
        res = scan_code(code, mode="project", local_modules=local)
        if res.blocked:
            out.append(Check(f"{p}: safety scan", False, "; ".join(f"line {f.line}: {f.message}" if f.line else f.message for f in res.blocked)))
        else:
            out.append(Check(f"{p}: syntax and safety scan", True))
    return out


class _Page(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.refs: list[tuple[str, str]] = []             # (tag, url)
        self.module_srcs: set[str] = set()
        self.inline: list[tuple[str, bool]] = []          # (code, is_module)
        self._script: list[str] | None = None
        self._script_module = False

    def handle_starttag(self, tag, attrs):
        a = {k: (v or "") for k, v in attrs}
        if tag == "script":
            if a.get("src"):
                self.refs.append((tag, a["src"]))
                if a.get("type") == "module":
                    self.module_srcs.add(a["src"])
            else:
                self._script, self._script_module = [], a.get("type") == "module"
        elif tag == "link" and a.get("href") and re.search(r"stylesheet|icon|modulepreload", a.get("rel", ""), re.I):
            self.refs.append((tag, a["href"]))
        elif tag in ("img", "source", "video", "audio") and a.get("src"):
            self.refs.append((tag, a["src"]))

    def handle_data(self, data):
        if self._script is not None:
            self._script.append(data)

    def handle_endtag(self, tag):
        if tag == "script" and self._script is not None:
            code = "".join(self._script)
            if code.strip():
                self.inline.append((code, self._script_module))
            self._script = None


_SKIP = re.compile(r"^(#|mailto:|tel:|data:|javascript:|blob:)", re.I)
_EXTERNAL = re.compile(r"^(https?:)?//", re.I)


def _node_check(node: str, code: str, module: bool) -> str | None:
    """None if the JavaScript parses, otherwise the first line of the error."""
    with tempfile.TemporaryDirectory(prefix="forgeai-js-") as d:
        f = Path(d) / ("check.mjs" if module else "check.js")
        f.write_text(code, encoding="utf-8")
        try:
            r = subprocess.run([node, "--check", str(f)], capture_output=True, text=True, timeout=15)
        except (subprocess.TimeoutExpired, OSError) as e:
            return f"could not run Node.js: {e}"
    if r.returncode == 0:
        return None
    lines = [ln for ln in r.stderr.splitlines() if ln.strip() and not ln.startswith("Node.js v")]
    msg = next((ln for ln in lines if "Error" in ln), lines[0] if lines else "syntax error")
    return msg.strip()[:300]


def check_web(project_dir: Path, paths: list[str]) -> list[Check]:
    out: list[Check] = []
    node = shutil.which("node")
    node_missing_noted = False
    js_files = [p for p in paths if p.endswith(".js")]
    module_files: set[str] = set()

    for html in [p for p in paths if p.endswith(".html")]:
        page = _Page()
        try:
            page.feed((project_dir / html).read_text(encoding="utf-8", errors="replace"))
        except Exception as e:  # noqa: BLE001  (HTMLParser is lenient; this is a last resort)
            out.append(Check(f"{html}: parse", False, str(e)))
            continue
        base = posixpath.dirname(html)
        missing, external = [], []
        for tag, url in page.refs:
            if _SKIP.match(url):
                continue
            if _EXTERNAL.match(url):
                external.append(url)
                continue
            target = posixpath.normpath(posixpath.join(base, url.split("#")[0].split("?")[0]))
            if target.startswith("..") or not (project_dir / target).is_file():
                missing.append(f"<{tag}> {url}")
        out.append(Check(f"{html}: local files referenced", not missing, ("missing: " + ", ".join(missing)) if missing else ""))
        if external:
            out.append(Check(f"{html}: external resources", True, "will not load in the preview (network is blocked): " + ", ".join(external[:4]), warn=True))
        for src in page.module_srcs:
            module_files.add(posixpath.normpath(posixpath.join(base, src)))
        for i, (code, is_module) in enumerate(page.inline, 1):
            if node:
                err = _node_check(node, code, is_module)
                out.append(Check(f"{html}: inline script {i} syntax", err is None, err or ""))
            elif not node_missing_noted:
                node_missing_noted = True
                out.append(Check("JavaScript syntax", True, "skipped: Node.js was not found", warn=True))

    for js in js_files:
        code = (project_dir / js).read_text(encoding="utf-8", errors="replace")
        if node:
            err = _node_check(node, code, js in module_files)
            out.append(Check(f"{js}: syntax", err is None, err or ""))
        elif not node_missing_noted:
            node_missing_noted = True
            out.append(Check("JavaScript syntax", True, "skipped: Node.js was not found", warn=True))
        if re.search(r"\b(fetch|XMLHttpRequest|WebSocket)\b", code):
            out.append(Check(f"{js}: network calls", True, "network requests are blocked in the preview", warn=True))
    return out
