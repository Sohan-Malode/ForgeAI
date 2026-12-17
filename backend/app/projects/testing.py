"""Run a project's checks (and, for Python, its unit tests in the guarded runner) and record the outcome."""
from __future__ import annotations
import re
from pathlib import Path

from .checks import check_python, check_web
from .runner import run_python
from .store import ProjectStore

_RAN = re.compile(r"Ran (\d+) tests?")


def evaluate_project(project_dir: Path, kind: str, paths: list[str], *, timeout: float = 60) -> dict:
    """Pure evaluation (no recording). Returns {ok, checks, tests, problems} where problems feed the repair loop."""
    problems: list[str] = []
    if kind == "python":
        checks = check_python(project_dir, paths)
        problems += [f"{c.name}: {c.detail}" for c in checks if not c.ok]
        tests = None
        if not problems:
            r = run_python(project_dir, mode="module", target="unittest", argv=["discover", "-s", ".", "-p", "test_*.py"], timeout=timeout)
            m = _RAN.search(r.output)
            count = int(m.group(1)) if m else 0
            tests = {"ran": True, "count": count, "exit_code": r.exit_code, "output": r.output, "timed_out": r.timed_out, "duration_ms": r.duration_ms}
            if r.timed_out:
                problems.append(f"The tests did not finish within {timeout:g}s (an endless loop or a program waiting for input?)")
            elif count == 0:
                problems.append("No tests were found. Put unittest tests in a root-level file named test_*.py")
            elif not r.ok:
                problems.append("The unit tests failed:\n" + r.output[-2500:])
        return {"ok": not problems, "checks": [c.public() for c in checks], "tests": tests, "problems": problems}
    checks = check_web(project_dir, paths)
    problems += [f"{c.name}: {c.detail}" for c in checks if not c.ok]
    return {"ok": not problems, "checks": [c.public() for c in checks], "tests": None, "problems": problems}


def run_project_tests(store: ProjectStore, name: str, *, timeout: float = 60, record: bool = True) -> dict:
    m = store.refresh_files(name)
    out = evaluate_project(store.project_dir(name), m["kind"], [f["path"] for f in m["files"]], timeout=timeout)
    if record:
        store.update(name, status="passing" if out["ok"] else "failing", last_checked=store.now())
        t = out["tests"]
        summary = ("all checks passed" if out["ok"] else "; ".join(out["problems"])[:200]) + (f" ({t['count']} tests)" if t else "")
        store.add_history(name, {"kind": "test", "ok": out["ok"], "summary": summary, "details": {"checks": out["checks"], "tests": t}})
    return out
