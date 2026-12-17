import asyncio, json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.agent.intent import classify_intent
from app.agent.orchestrator import run_agent_turn
from app.agent.planner import parse_plan, planner_messages
from app.agent.tools import get_registry
from app.services.base import StreamChunk
from app.toolkit.factory import ToolFactory
from app.toolkit.registry import build_registry
from app.toolkit.spec import validate_spec
from app.toolkit.store import ToolStore
from tests.test_toolkit import good_spec

def events(raw_list):
    out = []
    for raw in raw_list:
        ev, data = raw.strip().split("\n", 1); out.append((ev[7:], json.loads(data[6:])))
    return out

class RouterFake:
    """Answers the tool-generation call and the planning call differently, like a real model would."""
    def __init__(self, plan=None, spec=None): self.plan, self.spec, self.sent = plan, spec, None
    async def complete_json(self, model, messages, schema, **opts):
        return json.dumps(self.spec if "code" in schema["properties"] else self.plan)
    async def stream_chat(self, model, messages, **opts):
        self.sent = messages; yield StreamChunk("content", "ok")

class Saver:
    def __init__(self): self.saved, self.runs = [], []
    def save(self, t): self.saved.append(t); return 1 if t.strip() else None
    def on_run(self, s): self.runs.append(s)

class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name); self.ws = self.root / "ws"; self.ws.mkdir()
        (self.ws / "notes.txt").write_text("one two three four five", encoding="utf-8")
        self.store = ToolStore(self.root / "tools")
    def tearDown(self): self.tmp.cleanup()
    def turn(self, fake, text, saver, factory=True):
        reg = build_registry(self.store)
        tf = ToolFactory(fake, "m", self.store, set(get_registry())).run if factory else None
        return run_agent_turn(provider=fake, model="m", user_text=text, history=[("user", text)], system_prompt="SYS", workspace=self.ws,
                              registry=reg, options={}, context_tokens=4096, think=None, save=saver.save, on_run=saver.on_run,
                              tool_factory=tf, meta=None)
    def collect(self, gen):
        async def go(): return [x async for x in gen]
        return events(asyncio.run(go()))
    def approve(self, spec=None):
        s, errs = validate_spec(spec or good_spec()); self.assertEqual(errs, [])
        self.store.create_draft({"name": s.name, "description": s.description, "params": s.params, "dependencies": []}, s.code, s.tests)
        self.store.update(s.name, status="approved", enabled=True)

class BuildToolFlow(Base):
    def test_intent(self): self.assertEqual(classify_intent("Create a tool that converts CSV to JSON").intent, "build_tool")
    def test_request_produces_a_draft_and_an_honest_answer(self):
        f, s = RouterFake(spec=good_spec()), Saver()
        ev = self.collect(self.turn(f, "Create a tool that counts the words in a text", s)); names = [e for e, _ in ev]
        self.assertEqual(names[:3], ["planning", "plan", "step"]); self.assertEqual(names[-2:], ["done", "run"])
        plan = [d for e, d in ev if e == "plan"][0]
        self.assertEqual((plan["intent"], plan["planner"], len(plan["steps"])), ("build_tool", "factory", 5))
        run = [d for e, d in ev if e == "run"][0]
        self.assertEqual(run["status"], "completed"); self.assertEqual([x["status"] for x in run["steps"]], ["done"] * 5)
        self.assertEqual(run["steps"][-1]["args"], {"tool": "word_count"})
        m = self.store.manifest("word_count"); self.assertEqual((m["status"], m["enabled"]), ("draft", False))
        last = f.sent[-1]["content"]; self.assertIn("DRAFT tool 'word_count'", last); self.assertIn("never claim", last.lower()); self.assertEqual(f.sent[0]["content"], "SYS")
        self.assertEqual(s.runs[-1].status, "completed")
    def test_failed_generation_is_reported_as_failed_with_nothing_saved(self):
        evil = good_spec(code="import socket\ndef run(text):\n    return 1\n")
        f, s = RouterFake(spec=evil), Saver()
        ev = self.collect(self.turn(f, "Create a tool that counts words", s)); run = [d for e, d in ev if e == "run"][0]
        self.assertIn(run["status"], ("failed", "partial")); self.assertEqual(self.store.list(), []); self.assertIn("FAILED", f.sent[-1]["content"])
    def test_stop_during_generation_leaves_no_running_steps(self):
        class Slow(RouterFake):
            async def complete_json(self, *a, **k): await asyncio.sleep(3600)
        s = Saver()
        async def go():
            gen = self.turn(Slow(), "Create a tool that counts words", s)
            async for raw in gen:
                if raw.startswith("event: step"): break
            await gen.aclose()
        asyncio.run(go())
        self.assertEqual(s.runs[0].status, "cancelled"); self.assertFalse(any(x.status == "running" for x in s.runs[0].steps)); self.assertEqual(self.store.list(), [])
    def test_without_a_factory_the_request_is_planned_but_not_executed(self):
        f, s = RouterFake(plan={"goal": "g", "steps": [{"title": "Design", "tool": "none"}]}), Saver()
        ev = self.collect(self.turn(f, "Create a tool that counts words", s, factory=False)); run = [d for e, d in ev if e == "run"][0]; self.assertEqual(run["status"], "blocked")

class UsingApprovedTools(Base):
    def plan(self, args_json):
        return {"goal": "count", "steps": [{"title": "Read notes", "tool": "read_file", "path": "notes.txt"},
                                           {"title": "Count the words", "tool": "word_count", "args_json": args_json}]}
    def test_planner_prompt_lists_approved_tools_with_their_parameters(self):
        self.approve(); msgs = planner_messages("analyze_files", "x", "snapshot", build_registry(self.store))
        self.assertIn("word_count(text)", msgs[0]["content"]); self.assertIn("args_json", msgs[0]["content"])
    def test_agent_runs_an_approved_tool_with_json_arguments(self):
        self.approve(); f, s = RouterFake(plan=self.plan('{"text": "one two three four five"}')), Saver()
        ev = self.collect(self.turn(f, "analyze notes.txt with word_count", s))
        run = [d for e, d in ev if e == "run"][0]; self.assertEqual(run["status"], "completed")
        step = run["steps"][1]; self.assertEqual((step["tool"], step["status"]), ("word_count", "done")); self.assertEqual(json.loads(step["detail"]), 5)
        self.assertIn("### word_count", f.sent[-1]["content"]); self.assertEqual(self.store.history("word_count")[0]["source"], "agent")
    def test_bad_arguments_fail_the_step_visibly(self):
        self.approve()
        for aj, expect in [("not json", "valid JSON"), ('{"text": 5}', "must be a string"), ('{"wrong": 1}', "Unknown argument"), ("[1]", "JSON object")]:
            f, s = RouterFake(plan=self.plan(aj)), Saver()
            ev = self.collect(self.turn(f, "analyze notes.txt with word_count", s)); step = [d for e, d in ev if e == "run"][0]["steps"][1]
            self.assertEqual(step["status"], "failed", aj); self.assertIn(expect, step["summary"], aj)
    def test_unapproved_or_disabled_tools_are_ignored_by_the_planner(self):
        s_, _ = validate_spec(good_spec()); self.store.create_draft({"name": "word_count", "description": "d", "params": s_.params, "dependencies": []}, s_.code, s_.tests)
        plan = parse_plan(json.dumps(self.plan('{"text": "a"}')), build_registry(self.store)); self.assertIsNone(plan.steps[1].tool)  # draft: unknown tool
        self.store.update("word_count", status="approved", enabled=False); self.assertNotIn("word_count", build_registry(self.store))

if __name__ == "__main__": unittest.main()
