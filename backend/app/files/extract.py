"""Safe text extraction from user files, done in a separate guarded process. Stdlib only."""
from __future__ import annotations
import json
import os
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path

WORKER = Path(__file__).with_name("worker.py")
MARK = "@@FORGE_EXTRACT@@"
OUTPUT_LIMIT = 6_000_000

TEXT_EXT = {".txt", ".md", ".py", ".js", ".mjs", ".ts", ".tsx", ".jsx", ".html", ".css", ".xml", ".yaml", ".yml", ".toml", ".ini",
            ".log", ".sql", ".sh", ".bat", ".c", ".cpp", ".h", ".java", ".go", ".rs", ".rb", ".php", ".cs"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp"}
KINDS = {".pdf": "pdf", ".docx": "docx", ".xlsx": "xlsx", ".csv": "csv", ".tsv": "csv", ".json": "json",
         **{e: "text" for e in TEXT_EXT}, **{e: "image" for e in IMAGE_EXT}}
LIMITS = {"max_chars": 40_000, "max_bytes": 2_000_000, "max_pages": 60, "max_sheets": 10, "max_rows_sample": 1000, "max_unpacked": 200_000_000}


def kind_of(name: str) -> str | None:
    return KINDS.get(os.path.splitext(name)[1].lower())


def supported_extensions() -> list[str]:
    return sorted(KINDS)


def sniff(path: Path, kind: str) -> bool:
    """Does the content match what the extension claims? (Stops spoofed or corrupt files before any parser sees them.)"""
    try:
        with path.open("rb") as f:
            head = f.read(1024)
    except OSError:
        return False
    if kind == "pdf":
        return b"%PDF-" in head
    if kind in ("docx", "xlsx"):
        return head.startswith(b"PK\x03\x04")
    if kind == "image":
        return (head.startswith(b"\x89PNG\r\n\x1a\n") or head.startswith(b"\xff\xd8\xff") or head[:4] == b"GIF8"
                or (head[:4] == b"RIFF" and head[8:12] == b"WEBP") or head[:2] == b"BM")
    return b"\x00" not in head[:1024]   # text, csv, json


@dataclass
class ExtractResult:
    ok: bool
    kind: str = ""
    text: str = ""
    truncated: bool = False
    meta: dict = field(default_factory=dict)
    summary: str = ""
    error: str | None = None
    image_b64: str | None = None


def extract(path: Path, *, kind: str | None = None, timeout: float = 30, want_image: bool = False) -> ExtractResult:
    kind = kind or kind_of(path.name)
    if kind is None:
        return ExtractResult(False, error="Unsupported file type")
    if not path.is_file():
        return ExtractResult(False, kind=kind, error="File not found")
    req = json.dumps({"path": str(path), "kind": kind, "limits": LIMITS, "want_image": want_image}).encode("ascii")
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
    with tempfile.TemporaryDirectory(prefix="forgeai-extract-") as scratch:
        proc = subprocess.Popen([sys.executable, "-I", "-X", "utf8", str(WORKER)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, cwd=scratch, env=env)
        chunks: list[bytes] = []

        def reader() -> None:
            data = proc.stdout.read(OUTPUT_LIMIT + 1)  # type: ignore[union-attr]
            chunks.append(data)
            if len(data) > OUTPUT_LIMIT:
                proc.kill()

        t = threading.Thread(target=reader, daemon=True)
        t.start()
        try:
            proc.stdin.write(req)  # type: ignore[union-attr]
            proc.stdin.close()  # type: ignore[union-attr]
        except OSError:
            pass
        timed_out = False
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
            proc.wait()
        t.join(5)
        proc.stdout.close()  # type: ignore[union-attr]
    out = b"".join(chunks).decode("utf-8", "replace")
    if timed_out:
        return ExtractResult(False, kind=kind, error=f"Reading the file took longer than {timeout:g}s")
    i = out.rfind(MARK)
    if i < 0:
        return ExtractResult(False, kind=kind, error="The file could not be read: " + out.strip()[:200])
    try:
        d = json.loads(out[i + len(MARK):].strip().splitlines()[0])
    except (ValueError, IndexError):
        return ExtractResult(False, kind=kind, error="The file reader returned unreadable output")
    if not d.get("ok"):
        return ExtractResult(False, kind=kind, error=d.get("error") or "The file could not be read")
    return ExtractResult(True, kind, d.get("text", ""), bool(d.get("truncated")), d.get("meta", {}), d.get("summary", ""), None, d.get("image_b64"))
