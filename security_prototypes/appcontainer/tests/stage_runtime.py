"""Copy only the active standard Python runtime into a caller-created test directory."""
from __future__ import annotations

import shutil
from pathlib import Path
import sys


def main() -> int:
    if sys.platform != "win32":
        print("Runtime staging requires Windows", file=sys.stderr)
        return 2
    if len(sys.argv) != 2:
        print("Usage: stage_runtime.py <existing-destination-directory>", file=sys.stderr)
        return 64
    destination = Path(sys.argv[1]).resolve(strict=True)
    source = Path(sys.base_prefix)
    if any(destination.iterdir()):
        print("Destination must be empty", file=sys.stderr)
        return 65

    python_exe = source / "python.exe"
    stdlib = source / "Lib"
    dlls = source / "DLLs"
    if not python_exe.is_file() or not stdlib.is_dir() or not dlls.is_dir():
        print("Expected python.exe, Lib, and DLLs in the active base Python runtime", file=sys.stderr)
        return 66

    shutil.copy2(python_exe, destination / "python.exe")
    for name in ("python3.dll", f"python{sys.version_info.major}{sys.version_info.minor}.dll",
                 "vcruntime140.dll", "vcruntime140_1.dll"):
        file = source / name
        if file.is_file():
            shutil.copy2(file, destination / name)

    def ignore_stdlib(_directory: str, names: list[str]) -> set[str]:
        excluded = {"site-packages", "test", "tests", "idlelib", "turtledemo", "tkinter",
                    "ensurepip", "venv", "__pycache__"}
        return excluded.intersection(names)

    shutil.copytree(stdlib, destination / "Lib", ignore=ignore_stdlib)
    shutil.copytree(dlls, destination / "DLLs", ignore=shutil.ignore_patterns("__pycache__"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
