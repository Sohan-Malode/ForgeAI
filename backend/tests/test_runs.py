import asyncio, json, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.runs import RunBusy, RunManager
from app.services.sse import sse

def ev(i): return sse("token", {"t": str(i)})
def names(events): return [e.split("\n")[0][7:] for e in events]

async def counter(n, delay=0.0, log=None):
    try:
        for i in range(n):
            if delay: await asyncio.sleep(delay)
            yield ev(i)
        yield sse("done", {})
    finally:
        if log is not None: log.append("closed")

class RunTests(unittest.TestCase):
    def test_a_run_finishes_even_if_nobody_is_listening(self):
        async def go():
            m = RunManager(); h = m.start(1, lambda: counter(5, 0.01))
            await asyncio.sleep(0.2)                       # no subscriber at all
            self.assertTrue(h.finished); self.assertEqual(len(h.events), 6); self.assertIsNone(m.active())
        asyncio.run(go())
    def test_leaving_early_does_not_stop_the_run_and_a_late_client_gets_everything(self):
        async def go():
            m = RunManager(); h = m.start(1, lambda: counter(6, 0.02)); got = []
            async for e in m.subscribe(h):
                got.append(e)
                if len(got) == 2: break                    # the browser navigated away
            await asyncio.sleep(0.3)
            self.assertTrue(h.finished); self.assertFalse(h.cancelled)
            replay = [e async for e in m.subscribe(m.get(1))]
            self.assertEqual(replay, h.events); self.assertEqual(names(replay)[-1], "done")
        asyncio.run(go())
    def test_reattach_mid_run_replays_then_follows_live(self):
        async def go():
            m = RunManager(); h = m.start(1, lambda: counter(8, 0.03)); await asyncio.sleep(0.1)
            self.assertFalse(h.finished); seen_before = len(h.events); self.assertGreater(seen_before, 0)
            got = [e async for e in m.subscribe(h)]
            self.assertEqual(got, h.events); self.assertEqual(len(got), 9)
        asyncio.run(go())
    def test_several_subscribers(self):
        async def go():
            m = RunManager(); h = m.start(1, lambda: counter(5, 0.02))
            a, b = await asyncio.gather(_all(m, h), _all(m, h)); self.assertEqual(a, b); self.assertEqual(len(a), 6)
        async def _all(m, h): return [e async for e in m.subscribe(h)]
        asyncio.run(go())
    def test_cancel_runs_the_generators_cleanup_and_tells_clients(self):
        async def go():
            log = []; m = RunManager(); h = m.start(1, lambda: counter(1000, 0.05, log)); await asyncio.sleep(0.12)
            self.assertTrue(m.cancel(1)); got = [e async for e in m.subscribe(h)]
            self.assertTrue(h.finished and h.cancelled); self.assertEqual(names(got)[-1], "cancelled"); self.assertEqual(log, ["closed"]); self.assertIsNone(m.active())
            self.assertFalse(m.cancel(1)); self.assertFalse(m.cancel(99))
        asyncio.run(go())
    def test_only_one_run_at_a_time(self):
        async def go():
            m = RunManager(); h = m.start(1, lambda: counter(1000, 0.05))
            with self.assertRaises(RunBusy) as cm: m.start(2, lambda: counter(1))
            self.assertEqual(cm.exception.conv_id, 1); self.assertEqual(m.active().conv_id, 1)
            m.cancel(1); await asyncio.sleep(0.1); m.start(2, lambda: counter(1)); await asyncio.sleep(0.05)   # free again after it ends
            self.assertEqual(len(m.get(2).events), 2)
        asyncio.run(go())
    def test_parallel_mode_allows_different_chats_but_never_two_runs_in_one_chat(self):
        async def go():
            m = RunManager(); m.start(1, lambda: counter(1000, 0.05), parallel=True)
            h2 = m.start(2, lambda: counter(1000, 0.05), parallel=True)            # another chat: allowed
            self.assertEqual({h.conv_id for h in m.active_all()}, {1, 2})
            with self.assertRaises(RunBusy) as cm: m.start(1, lambda: counter(1), parallel=True)   # same chat: refused
            self.assertEqual(cm.exception.conv_id, 1)
            self.assertIsNone(m.blocking(3, True)); self.assertEqual(m.blocking(3, False).conv_id in (1, 2), True)
            with self.assertRaises(RunBusy): m.start(3, lambda: counter(1))                      # default mode: still one at a time
            m.cancel(1); await asyncio.sleep(0.1); self.assertEqual([h.conv_id for h in m.active_all()], [2])
            m.cancel(2); await asyncio.sleep(0.1); self.assertEqual(m.active_all(), []); self.assertTrue(h2.finished and h2.cancelled)
        asyncio.run(go())
    def test_a_crashing_generator_ends_the_stream_with_an_error_event(self):
        async def boom():
            yield ev(0); raise RuntimeError("kaboom")
        async def go():
            m = RunManager(); h = m.start(1, boom); got = [e async for e in m.subscribe(h)]
            self.assertEqual(names(got), ["token", "error"]); self.assertIn("kaboom", json.loads(got[-1].split("data: ")[1])["message"]); self.assertTrue(h.finished)
        asyncio.run(go())
    def test_finished_runs_are_forgotten_after_the_retention_time(self):
        async def go():
            m = RunManager(retain_seconds=0.05); m.start(1, lambda: counter(1)); await asyncio.sleep(0.02)
            self.assertIsNotNone(m.get(1)); await asyncio.sleep(0.1); self.assertIsNone(m.get(1))
        asyncio.run(go())
    def test_cancelling_the_subscriber_does_not_cancel_the_run(self):
        async def go():
            m = RunManager(); h = m.start(1, lambda: counter(6, 0.03))
            async def sub():
                async for _ in m.subscribe(h): pass
            t = asyncio.create_task(sub()); await asyncio.sleep(0.05); t.cancel()   # what Starlette does when the browser disconnects
            with self.assertRaises(asyncio.CancelledError): await t
            await asyncio.sleep(0.3); self.assertTrue(h.finished); self.assertFalse(h.cancelled); self.assertEqual(len(h.events), 7)
        asyncio.run(go())

if __name__ == "__main__": unittest.main()
