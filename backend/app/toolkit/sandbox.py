"""Run a tool in a separate process with a timeout, a clean environment, an empty scratch directory and a
capped output size. Never executes generated code inside the API server process. Stdlib only."""
from __future__ import annotations
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

HARNESS = Path(__file__).with_name("harness_main.py")
MARK = "@@FORGE_RESULT@@"
OUTPUT_LIMIT = 400_000


@dataclass
class SandboxResult:
    ok: bool
    result: Any = None
    error: str | None = None
    log: str = ""
    duration_ms: int = 0
    timed_out: bool = False


def run_in_sandbox(tool_dir: Path, args: dict, *, timeout: float = 10, deps_dir: Path | None = None) -> SandboxResult:
    req = json.dumps({"tool_dir": str(tool_dir), "args": args,
                      "deps_dir": str(deps_dir) if deps_dir and deps_dir.is_dir() else None}).encode("ascii")
    # Windows Python may create a literal "%SystemDrive%" entry in cwd if this variable is absent.
    # Keep the child environment restricted to these OS-required values.
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "SYSTEMDRIVE") if k in os.environ}
    t0 = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="forgeai-tool-") as scratch:
        proc = subprocess.Popen([sys.executable, "-I", str(HARNESS)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, cwd=scratch, env=env)
        chunks: list[bytes] = []

        def reader() -> None:
            data = proc.stdout.read(OUTPUT_LIMIT + 1)  # type: ignore[union-attr]
            chunks.append(data)
            if len(data) > OUTPUT_LIMIT:
                proc.kill()

        t = threading.Thread(target=reader, daemon=True)
        t.start()
        timed_out = False
        try:
            proc.stdin.write(req)  # type: ignore[union-attr]
            proc.stdin.close()  # type: ignore[union-attr]
        except OSError:
            pass
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
            proc.wait()
        t.join(5)
        proc.stdout.close()  # type: ignore[union-attr]
    ms = int((time.monotonic() - t0) * 1000)
    out = b"".join(chunks).decode("utf-8", "replace")
    if timed_out:
        return SandboxResult(False, error=f"Timed out after {timeout:g}s", duration_ms=ms, timed_out=True)
    if len(out) > OUTPUT_LIMIT:
        return SandboxResult(False, error="The tool produced too much output", duration_ms=ms)
    idx = out.rfind(MARK)
    if idx < 0:
        return SandboxResult(False, error="The tool crashed without a result: " + out.strip()[:300], duration_ms=ms)
    try:
        payload = json.loads(out[idx + len(MARK):].strip().splitlines()[0])
    except (json.JSONDecodeError, IndexError):
        return SandboxResult(False, error="The tool returned unreadable output", duration_ms=ms)
    return SandboxResult(bool(payload.get("ok")), payload.get("result"), payload.get("error"), payload.get("log", ""), ms)
