"""Dependency handling for generated tools. Installing packages only ever happens after explicit user approval,
into the tool's own folder, wheels only (so no package can run build scripts during installation)."""
from __future__ import annotations
import re
import subprocess
import sys
from pathlib import Path

PKG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,60}(==[A-Za-z0-9.!+_-]{1,30})?$")
MAX_PACKAGES = 5


def valid_package(spec: str) -> bool:
    return bool(PKG_RE.fullmatch(spec))


def install_command(packages: list[str], target: Path) -> list[str]:
    if not packages or len(packages) > MAX_PACKAGES or not all(valid_package(p) for p in packages):
        raise ValueError("invalid package list")
    return [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "--no-input",
            "--only-binary=:all:", "--target", str(target), *packages]


def install(packages: list[str], target: Path, timeout: float = 300) -> tuple[bool, str]:
    """Run pip. Returns (ok, last lines of output)."""
    cmd = install_command(packages, target)
    target.mkdir(parents=True, exist_ok=True)
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        return False, f"pip timed out after {timeout:g}s"
    except OSError as e:
        return False, f"could not run pip: {e}"
    tail = "\n".join((r.stdout + r.stderr).strip().splitlines()[-8:])
    return r.returncode == 0, tail
