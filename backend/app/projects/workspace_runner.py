"""Restricted, one-shot Python runner for approved workspace scripts.

This is defense in depth, NOT an OS security boundary. Use Windows Sandbox/VM for hostile code.
"""
from __future__ import annotations
import json, os, subprocess, sys, tempfile, time, threading
from pathlib import Path
from dataclasses import dataclass

HARNESS = Path(__file__).with_name('workspace_harness.py')
MAX_OUTPUT = 64 * 1024
MAX_TIMEOUT = 30

@dataclass
class ExecutionResult:
    ok: bool
    exit_code: int | None
    output: str
    timed_out: bool
    duration_ms: int


def run_workspace_script(workspace: Path, relative_path: str, argv: list[str], timeout: int) -> ExecutionResult:
    target = (workspace / relative_path).resolve(strict=True)
    root = workspace.resolve(strict=True)
    if not target.is_relative_to(root) or not target.is_file() or target.suffix.lower() != '.py':
        raise ValueError('Execution target must be a Python file inside the workspace')
    if target.is_symlink():
        raise ValueError('Symbolic links cannot be executed')
    timeout = max(1, min(int(timeout), MAX_TIMEOUT))
    with tempfile.TemporaryDirectory(prefix='forgeai-exec-') as scratch:
        request = json.dumps({'target': str(target), 'workspace': str(root), 'scratch': scratch,
                              'argv': argv}, ensure_ascii=True).encode('ascii')
        env = {k: os.environ[k] for k in ('SYSTEMROOT', 'WINDIR', 'PATH') if k in os.environ}
        env.update({'TEMP': scratch, 'TMP': scratch, 'TMPDIR': scratch, 'PYTHONIOENCODING': 'utf-8'})
        started = time.monotonic()
        proc = subprocess.Popen([sys.executable, '-I', '-X', 'utf8', str(HARNESS)], cwd=str(root),
                                env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT)
        chunks: list[bytes] = []
        exceeded = threading.Event()
        def read_output() -> None:
            data = proc.stdout.read(MAX_OUTPUT + 1)
            chunks.append(data)
            if len(data) > MAX_OUTPUT:
                exceeded.set()
                proc.kill()
        reader = threading.Thread(target=read_output, daemon=True)
        reader.start()
        try:
            proc.stdin.write(request)
            proc.stdin.close()
        except OSError:
            pass
        timed_out = False
        try:
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            proc.kill()
            proc.wait()
        reader.join(5)
        proc.stdout.close()
        out = b''.join(chunks)
        duration = int((time.monotonic() - started) * 1000)
        clipped = out[:MAX_OUTPUT].decode('utf-8', 'replace')
        if exceeded.is_set():
            clipped += '\n[execution stopped: output exceeded 64 KB]'
        if timed_out:
            clipped += f'\n[execution stopped after {timeout} seconds]'
        code = None if timed_out else proc.returncode
        return ExecutionResult(code == 0 and not timed_out and not exceeded.is_set(),
                               code, clipped, timed_out, duration)
