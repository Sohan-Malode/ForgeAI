"""Run generated project code in a separate, guarded process. Stdlib only."""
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
from typing import Sequence

HARNESS = Path(__file__).with_name("harness_project.py")
OUTPUT_LIMIT = 200_000
SHOWN_CHARS = 60_000


@dataclass
class RunOutcome:
    ok: bool
    exit_code: int | None
    output: str
    timed_out: bool = False
    duration_ms: int = 0


def run_python(project_dir: Path, *, mode: str, target: str, argv: Sequence[str] = (), stdin: str = "",
               timeout: float = 60) -> RunOutcome:
    """mode "module": python -m target ...; mode "script": python target ... (relative to the project)."""
    with tempfile.TemporaryDirectory(prefix="forgeai-scratch-") as scratch:
        req = json.dumps({"project_dir": str(project_dir), "extra_allowed": [scratch], "mode": mode, "target": target,
                          "argv": list(argv), "stdin": stdin}).encode("ascii")
        env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR") if k in os.environ}
        env.update({"TEMP": scratch, "TMP": scratch, "TMPDIR": scratch})  # tempfile writes land in the allowed scratch dir
        t0 = time.monotonic()
        proc = subprocess.Popen([sys.executable, "-I", "-X", "utf8", str(HARNESS)], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=str(project_dir), env=env)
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
    ms = int((time.monotonic() - t0) * 1000)
    raw = b"".join(chunks)
    text = raw[:OUTPUT_LIMIT].decode("utf-8", "replace")
    if len(text) > SHOWN_CHARS:
        text = text[:SHOWN_CHARS] + "\n[output shortened]"
    if timed_out:
        text += f"\n[stopped: time limit of {timeout:g}s reached]"
    elif len(raw) > OUTPUT_LIMIT:
        text += "\n[stopped: too much output]"
    code = None if timed_out else proc.returncode
    return RunOutcome(ok=(code == 0 and not timed_out and len(raw) <= OUTPUT_LIMIT), exit_code=code, output=text,
                      timed_out=timed_out, duration_ms=ms)
