"""Stage only the active CPython 3.13.14 x64 runtime and standard library."""
from __future__ import annotations

import json
import os
import platform
import shutil
import struct
import sys
from pathlib import Path


def main() -> int:
    if sys.platform != "win32" or len(sys.argv) != 2:
        print("Usage: stage_runtime.py <empty-destination>", file=sys.stderr)
        return 64
    if sys.implementation.name != "cpython" or platform.python_version() != "3.13.14" or struct.calcsize("P") != 8:
        print(f"Refusing unsupported runtime: {sys.implementation.name} {platform.python_version()} {struct.calcsize('P') * 8}-bit", file=sys.stderr)
        return 3
    destination = Path(sys.argv[1]).resolve(strict=True)
    if any(destination.iterdir()):
        print("Destination must be empty", file=sys.stderr)
        return 65
    source = Path(sys.base_prefix)
    system_root = Path(os.environ.get("SystemRoot", ""))
    required = {
        "python.exe": source / "python.exe", "python3.dll": source / "python3.dll",
        "python313.dll": source / "python313.dll", "Lib": source / "Lib", "DLLs": source / "DLLs",
    }
    for name in ("vcruntime140.dll", "vcruntime140_1.dll"):
        required[name] = next((p for p in (source / name, system_root / "System32" / name) if p.is_file()), source / name)
    missing = [name for name, path in required.items()
               if not (path.is_dir() if name in {"Lib", "DLLs"} else path.is_file())]
    if missing:
        print("Missing required runtime DLLs/files: " + ", ".join(missing), file=sys.stderr)
        return 66
    copied = []
    for name in ("python.exe", "python3.dll", "python313.dll", "vcruntime140.dll", "vcruntime140_1.dll"):
        shutil.copy2(required[name], destination / name)
        copied.append(name)
    excluded = {"site-packages", "test", "tests", "idlelib", "turtledemo", "tkinter", "ensurepip", "venv", "__pycache__"}
    shutil.copytree(source / "Lib", destination / "Lib",
                    ignore=lambda _directory, names: excluded.intersection(names))
    shutil.copytree(source / "DLLs", destination / "DLLs", ignore=shutil.ignore_patterns("__pycache__"))
    report = {"source": str(source), "destination": str(destination), "python": "3.13.14",
              "implementation": "cpython", "architecture": "x64", "copied_runtime_files": copied,
              "stdlib_directories": ["Lib", "DLLs"], "third_party_packages_copied": False}
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
