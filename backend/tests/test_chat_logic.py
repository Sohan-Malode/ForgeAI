import asyncio, json, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.base import ProviderError, StreamChunk
from app.services.chat_stream import stream_reply
from app.services.context import build_context, estimate_tokens
from app.services.ollama_protocol import parse_chat_line
from app.services.sse import sse
from app.services.titles import make_title


def events(raw):
    out = []
    for block in raw.strip().split("\n\n"):
        ev, data = block.split("\n", 1)
        out.append((ev[len("event: "):], json.loads(data[len("data: "):])))
    return out

class Fake:
    def __init__(self, chunks, fail=None, hang_after=None):
        self.chunks, self.fail, self.hang_after = chunks, fail, hang_after
        self.seen = {}
    async def stream_chat(self, model, messages, **opts):
        self.seen = opts
        for i, c in enumerate(self.chunks):
            yield c
            if self.hang_after is not None and i + 1 == self.hang_after:
                await asyncio.sleep(3600)
        if self.fail:
            raise ProviderError(self.fail)

class Saver:
    def __init__(self): self.saved = []
    def __call__(self, text):
        self.saved.append(text); return 7 if text.strip() else None

async def collect(gen):
    return [x async for x in gen]

class StreamTests(unittest.TestCase):
    def test_normal_flow(self):
        s = Saver()
        gen = stream_reply(Fake([StreamChunk("content", "Hel"), StreamChunk("content", "lo\n")]), "m", [], options={}, save=s, meta={"title": "T"})
        ev = events("".join(asyncio.run(collect(gen))))
        self.assertEqual([e for e, _ in ev], ["meta", "token", "token", "done"])
        self.assertEqual(s.saved, ["Hello\n"]); self.assertEqual(ev[-1][1]["message_id"], 7)
        self.assertEqual(ev[2][1]["t"], "lo\n")  # newline survives SSE framing
    def test_think_flag_and_options_reach_provider(self):
        f = Fake([StreamChunk("content", "x")])
        asyncio.run(collect(stream_reply(f, "m", [], options={"num_ctx": 4096}, save=Saver(), think=False)))
        self.assertEqual(f.seen, {"think": False, "num_ctx": 4096})
    def test_thinking_signalled_once_not_stored(self):
        s = Saver()
        gen = stream_reply(Fake([StreamChunk("thinking", "a"), StreamChunk("thinking", "b"), StreamChunk("content", "x")]), "m", [], options={}, save=s)
        ev = events("".join(asyncio.run(collect(gen))))
        self.assertEqual([e for e, _ in ev], ["thinking", "token", "done"]); self.assertEqual(s.saved, ["x"])
    def test_error_keeps_partial(self):
        s = Saver()
        gen = stream_reply(Fake([StreamChunk("content", "par")], fail="boom"), "m", [], options={}, save=s)
        ev = events("".join(asyncio.run(collect(gen))))
        self.assertEqual(ev[-1][0], "error"); self.assertEqual(ev[-1][1]["message"], "boom"); self.assertEqual(s.saved, ["par"])
    def test_error_before_any_text_saves_nothing_useful(self):
        s = Saver()
        gen = stream_reply(Fake([], fail="down"), "m", [], options={}, save=s)
        ev = events("".join(asyncio.run(collect(gen))))
        self.assertEqual(ev[-1][1]["message_id"], None)
    def test_cancel_saves_partial(self):
        s = Saver()
        async def run():
            gen = stream_reply(Fake([StreamChunk("content", "ab"), StreamChunk("content", "cd")], hang_after=2), "m", [], options={}, save=s)
            await gen.__anext__(); await gen.__anext__()
            await gen.aclose()  # what Starlette does when the browser aborts
        asyncio.run(run())
        self.assertEqual(s.saved, ["abcd"])

class ProtocolTests(unittest.TestCase):
    def test_lines(self):
        ch, done = parse_chat_line('{"message":{"content":"hi"},"done":false}')
        self.assertEqual((ch, done), ([StreamChunk("content", "hi")], False))
        ch, done = parse_chat_line('{"message":{"role":"assistant","content":"","thinking":"hmm"},"done":false}')
        self.assertEqual(ch, [StreamChunk("thinking", "hmm")])
        self.assertEqual(parse_chat_line('{"done":true,"message":{"content":""}}'), ([], True))
        self.assertEqual(parse_chat_line("  "), ([], False))
        with self.assertRaises(ProviderError): parse_chat_line('{"error":"model not found"}')
        with self.assertRaises(ProviderError): parse_chat_line("{nope")

class ContextTests(unittest.TestCase):
    def test_keeps_all_when_small(self):
        h = [("user", "hi"), ("assistant", "hello"), ("user", "more")]
        r = build_context("sys", h, 4096)
        self.assertEqual(r.dropped, 0); self.assertEqual(len(r.messages), 4); self.assertEqual(r.messages[0]["role"], "system")
    def test_drops_oldest_and_starts_with_user(self):
        h = []
        for i in range(40): h += [("user", f"q{i} " + "x" * 300), ("assistant", f"a{i} " + "y" * 300)]
        h.append(("user", "latest"))
        r = build_context("sys", h, 2048)
        self.assertGreater(r.dropped, 0)
        self.assertEqual(r.messages[-1]["content"], "latest"); self.assertEqual(r.messages[1]["role"], "user")
        total = sum(estimate_tokens(m["content"]) for m in r.messages)
        self.assertLessEqual(total, 2048 - 1024 + 50)
    def test_oversized_newest_is_truncated_not_dropped(self):
        r = build_context("sys", [("user", "z" * 100000)], 2048)
        self.assertEqual(len(r.messages), 2); self.assertIn("truncated", r.messages[1]["content"]); self.assertLess(len(r.messages[1]["content"]), 4000)

class StabilityTests(unittest.TestCase):
    def test_window_start_moves_rarely_so_the_prompt_prefix_stays_cacheable(self):
        starts, hist = [], []
        for turn in range(60):  # a long chat of ~400-char replies
            hist += [("user", f"question {turn} " + "q" * 100), ("assistant", f"answer {turn} " + "a" * 400)]
            r = build_context("sys", hist, 2048)
            starts.append(r.dropped)
            self.assertEqual(r.messages[1]["role"], "user"); self.assertTrue(r.messages[1]["content"].startswith(hist[r.dropped][1][:8]))
        changes = sum(1 for a, b in zip(starts, starts[1:]) if a != b)
        self.assertLessEqual(changes, 24)  # per-message trimming would change it on (almost) every one of the 59 turns
        self.assertEqual(starts, sorted(starts))
    def test_stats_chunk_from_final_line(self):
        ch, done = parse_chat_line('{"done":true,"message":{"content":""},"prompt_eval_count":812,"prompt_eval_duration":4200000000,"eval_count":25,"eval_duration":5000000000,"load_duration":1500000000}')
        self.assertTrue(done); self.assertEqual(ch[0].kind, "stats")
        self.assertEqual(ch[0].data, {"prompt_tokens": 812, "prompt_s": 4.2, "reply_tokens": 25, "reply_s": 5.0, "load_s": 1.5})
    def test_stats_event_is_forwarded_not_stored(self):
        s = Saver()
        gen = stream_reply(Fake([StreamChunk("content", "x"), StreamChunk("stats", "", {"prompt_tokens": 5})]), "m", [], options={}, save=s)
        ev = events("".join(asyncio.run(collect(gen))))
        self.assertEqual([e for e, _ in ev], ["token", "stats", "done"]); self.assertEqual(s.saved, ["x"])

class MiscTests(unittest.TestCase):
    def test_sse_single_line(self):
        self.assertEqual(sse("token", {"t": "a\nb"}), 'event: token\ndata: {"t": "a\\nb"}\n\n')
    def test_titles(self):
        self.assertEqual(make_title("  "), "New chat")
        self.assertEqual(make_title("# Build **a** todo app"), "Build a todo app")
        t = make_title("Please write me a very long request about building a complete inventory system with barcodes")
        self.assertLessEqual(len(t), 49); self.assertTrue(t.endswith("…"))

if __name__ == "__main__": unittest.main()
