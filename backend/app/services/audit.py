"""Append-only audit log of sensitive actions (approvals, runs, deletions, settings changes). Stdlib only."""
from __future__ import annotations
import json
import logging
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


class AuditLog:
    def __init__(self, path: Path, max_bytes: int = 512_000, keep: int = 2000):
        self.path, self.max_bytes, self.keep = path, max_bytes, keep
        self._lock = threading.Lock()

    def record(self, event: str, **details: Any) -> None:
        """Never raises: a logging problem must not break the action being logged."""
        try:
            clean = {k: (v[:200] if isinstance(v, str) else v) for k, v in details.items()}
            line = json.dumps({"ts": datetime.now(timezone.utc).isoformat(timespec="seconds"), "event": event, **clean})
            with self._lock:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with self.path.open("a", encoding="utf-8") as f:
                    f.write(line + "\n")
                if self.path.stat().st_size > self.max_bytes:
                    lines = self.path.read_text(encoding="utf-8").splitlines()[-self.keep:]
                    self.path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        except Exception:  # noqa: BLE001
            log.exception("could not write the audit log")

    def recent(self, limit: int = 100) -> list[dict]:
        with self._lock:
            if not self.path.is_file():
                return []
            lines = self.path.read_text(encoding="utf-8").splitlines()[-limit:]
        rows = []
        for ln in lines:
            try:
                rows.append(json.loads(ln))
            except ValueError:
                continue
        return rows[::-1]

    def clear(self) -> None:
        with self._lock:
            if self.path.is_file():
                self.path.unlink()
