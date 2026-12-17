"""Background run manager: an agent turn keeps running when the browser disconnects, navigates away or reloads.

The orchestrator's SSE events are recorded in memory; any number of clients can (re)attach, replay everything from
the start and then follow live. Only an explicit cancel() stops a run. By default one run at a time (a local CPU model
cannot usefully serve two long requests at once); with `parallel=True` runs in DIFFERENT conversations may overlap, but a
conversation never has two runs at once. Stdlib only; must be used from the event loop.
"""
from __future__ import annotations
import asyncio
import logging
import time
from dataclasses import dataclass, field
from typing import AsyncIterator, Callable, Optional

from .sse import sse

log = logging.getLogger(__name__)


class RunBusy(RuntimeError):
    def __init__(self, conv_id: int):
        super().__init__(f"Another run is active (conversation {conv_id})")
        self.conv_id = conv_id


@dataclass
class RunHandle:
    conv_id: int
    started_at: float
    events: list[str] = field(default_factory=list)
    finished: bool = False
    finished_at: Optional[float] = None
    cancelled: bool = False
    task: Optional[asyncio.Task] = None
    _waiters: list = field(default_factory=list, repr=False)

    def _push(self, ev: str) -> None:
        self.events.append(ev)
        self._wake()

    def _wake(self) -> None:
        for f in self._waiters:
            if not f.done():
                f.set_result(None)
        self._waiters.clear()


class RunManager:
    def __init__(self, retain_seconds: float = 600):
        self.retain = retain_seconds
        self._runs: dict[int, RunHandle] = {}

    def active(self) -> Optional[RunHandle]:
        return next((h for h in self._runs.values() if not h.finished), None)

    def active_all(self) -> list[RunHandle]:
        return [h for h in self._runs.values() if not h.finished]

    def blocking(self, conv_id: int, parallel: bool = False) -> Optional[RunHandle]:
        """The run that stops a new request for `conv_id` from starting, if any. Without parallel mode any active run
        blocks it; with it only a run in the same conversation does."""
        return next((h for h in self._runs.values() if not h.finished and (not parallel or h.conv_id == conv_id)), None)

    def get(self, conv_id: int) -> Optional[RunHandle]:
        self._sweep()
        return self._runs.get(conv_id)

    def start(self, conv_id: int, factory: Callable[[], AsyncIterator[str]], parallel: bool = False) -> RunHandle:
        self._sweep()
        busy = self.blocking(conv_id, parallel)
        if busy:
            raise RunBusy(busy.conv_id)
        h = RunHandle(conv_id, time.time())
        self._runs[conv_id] = h
        h.task = asyncio.get_running_loop().create_task(self._pump(h, factory()))
        h.task.add_done_callback(lambda t: self._close_out(h, t))
        return h

    @staticmethod
    def _close_out(h: RunHandle, task: asyncio.Task) -> None:
        """Safety net: a task cancelled before it ever started never runs _pump's cleanup, which would leave the run
        'active' forever and block every later run. Idempotent."""
        if h.finished:
            return
        h.finished, h.finished_at = True, time.time()
        if task.cancelled():
            h.cancelled = True
            h._push(sse("cancelled", {}))
        h._wake()

    async def _pump(self, h: RunHandle, gen: AsyncIterator[str]) -> None:
        try:
            async for ev in gen:
                h._push(ev)
        except asyncio.CancelledError:
            # The generator has already run its own cancellation cleanup (it saves the partial reply and the run record).
            h.cancelled = True
            h._push(sse("cancelled", {}))
        except Exception as e:  # noqa: BLE001  (a bug must not leave clients hanging)
            log.exception("agent run failed")
            h._push(sse("error", {"message": f"Unexpected error: {e}", "message_id": None}))
        finally:
            h.finished = True
            h.finished_at = time.time()
            h._wake()

    async def subscribe(self, h: RunHandle, start: int = 0) -> AsyncIterator[str]:
        """Replay recorded events from `start`, then follow live until the run ends. Leaving early never affects the run."""
        i = start
        while True:
            while i < len(h.events):
                yield h.events[i]
                i += 1
            if h.finished:
                return
            fut = asyncio.get_running_loop().create_future()
            h._waiters.append(fut)
            try:
                await fut
            finally:
                if fut in h._waiters:
                    h._waiters.remove(fut)

    def cancel(self, conv_id: int) -> bool:
        h = self._runs.get(conv_id)
        if h and not h.finished and h.task:
            h.task.cancel()
            return True
        return False

    def cancel_all(self) -> None:
        for h in list(self._runs.values()):
            if not h.finished and h.task:
                h.task.cancel()

    def _sweep(self) -> None:
        now = time.time()
        for cid in [c for c, h in self._runs.items() if h.finished and h.finished_at and now - h.finished_at > self.retain]:
            del self._runs[cid]
