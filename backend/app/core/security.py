"""Workspace sandboxing helpers. Stdlib only; unit-tested in tests/test_security.py.

All filesystem access done on behalf of the AI must go through safe_join().
"""
from __future__ import annotations
import re
from pathlib import Path, PureWindowsPath

class SecurityError(ValueError):
    pass

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_WIN_RESERVED = {"CON","PRN","AUX","NUL",*(f"COM{i}" for i in range(1,10)),*(f"LPT{i}" for i in range(1,10))}

def validate_name(name: str) -> str:
    """Project / tool names: short, no separators, no Windows-reserved names."""
    if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
        raise SecurityError(f"Invalid name: {name!r}")
    if name.split(".")[0].upper() in _WIN_RESERVED or name.endswith("."):
        raise SecurityError(f"Reserved or invalid name: {name!r}")
    return name

def safe_join(root: Path, relative: str) -> Path:
    """Resolve `relative` under `root`, rejecting traversal, absolute paths,
    drive letters, ADS (':'), UNC paths and symlink escapes."""
    root = root.resolve()
    if not relative or "\x00" in relative:
        raise SecurityError("Empty or null-byte path")
    if ":" in relative or relative.startswith(("/", "\\")):
        raise SecurityError("Absolute, drive or stream paths are not allowed")
    parts = PureWindowsPath(relative.replace("/", "\\")).parts
    if any(p == ".." for p in parts):
        raise SecurityError("Path traversal is not allowed")
    target = (root / Path(*parts)).resolve()
    if target != root and root not in target.parents:
        raise SecurityError("Path escapes the workspace")
    return target

def safe_write(root: Path, relative: str, data: bytes, *, overwrite: bool = False) -> Path:
    """Write inside the workspace; refuses to overwrite unless explicitly allowed."""
    target = safe_join(root, relative)
    if target.exists() and not overwrite:
        raise SecurityError(f"Refusing to overwrite existing file: {relative}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    return target
