"""Serving generated web projects safely. Stdlib only.

Pages run in an opaque origin (CSP sandbox, no allow-same-origin) with network requests blocked, so generated
JavaScript cannot call ForgeAI's own API or reach the internet. Because an opaque origin has no localStorage,
a tiny in-memory stand-in is injected so ordinary apps keep working (their data resets when the preview reloads).
"""
from __future__ import annotations
import re
import zipfile
import io
import os
from pathlib import Path

PREVIEW_EXT = {".html", ".css", ".js", ".mjs", ".json", ".svg", ".md", ".txt"}
MIME = {".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
        ".mjs": "text/javascript; charset=utf-8", ".json": "application/json; charset=utf-8", ".svg": "image/svg+xml",
        ".md": "text/plain; charset=utf-8", ".txt": "text/plain; charset=utf-8"}   # explicit: Windows' registry can map .js to text/plain
CSP = ("sandbox allow-scripts allow-forms allow-modals; default-src 'self' 'unsafe-inline' data: blob:; "
       "connect-src 'none'; frame-ancestors 'self' http://localhost:5173 http://127.0.0.1:5173")

STORAGE_SHIM = ("<script>(function(){try{window.localStorage.getItem('x')}catch(e){var m=function(){var d={};return{"
                "getItem:function(k){return k in d?d[k]:null},setItem:function(k,v){d[k]=String(v)},"
                "removeItem:function(k){delete d[k]},clear:function(){d={}},key:function(i){return Object.keys(d)[i]||null},"
                "get length(){return Object.keys(d).length}}};try{Object.defineProperty(window,'localStorage',{value:m()});"
                "Object.defineProperty(window,'sessionStorage',{value:m()})}catch(_){}}})();</script>")


def preview_headers() -> dict[str, str]:
    return {"Content-Security-Policy": CSP, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer",
            "Cache-Control": "no-store", "Access-Control-Allow-Origin": "*"}   # * only so module scripts load from the opaque origin


def inject_shim(html: str) -> str:
    m = re.search(r"<head[^>]*>", html, re.I)
    if m:
        return html[: m.end()] + STORAGE_SHIM + html[m.end():]
    return STORAGE_SHIM + html


def mime_for(path: str) -> str:
    return MIME.get(os.path.splitext(path)[1].lower(), "application/octet-stream")


def zip_project(root: Path, max_bytes: int = 20_000_000) -> bytes:
    """Zip a project folder (no symlinks, no caches). Raises ValueError if it is unreasonably large."""
    buf, total = io.BytesIO(), 0
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in {"__pycache__", ".git", "node_modules", ".venv"} and not Path(dirpath, d).is_symlink())
            for fn in sorted(filenames):
                p = Path(dirpath, fn)
                if p.is_symlink() or fn.endswith(".pyc"):
                    continue
                total += p.stat().st_size
                if total > max_bytes:
                    raise ValueError("project is too large to download")
                z.write(p, p.relative_to(root).as_posix())
    return buf.getvalue()
