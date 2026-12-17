"""Disk usage helper for the Settings page. Stdlib only; never follows symlinks."""
from __future__ import annotations
import os
from pathlib import Path


def dir_size(path: Path, max_entries: int = 100_000) -> int:
    """Total bytes of a file or folder (symlinks are skipped; stops counting after max_entries files)."""
    try:
        if path.is_symlink():
            return 0
        if path.is_file():
            return path.stat().st_size
        if not path.is_dir():
            return 0
    except OSError:
        return 0
    total = seen = 0
    for dirpath, dirnames, filenames in os.walk(path):
        dirnames[:] = [d for d in dirnames if not Path(dirpath, d).is_symlink()]
        for fn in filenames:
            seen += 1
            if seen > max_entries:
                return total
            p = Path(dirpath, fn)
            try:
                if not p.is_symlink():
                    total += p.stat().st_size
            except OSError:
                continue
    return total
