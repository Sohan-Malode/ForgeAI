import asyncio, json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.agent.orchestrator import run_agent_turn
from app.agent.tools import get_registry
from app.projects.factory import ProjectFactory
from app.projects.store import ProjectStore
from app.services.base import ProviderError, StreamChunk
from app.toolkit.factory import FactoryOutcome

WEB_PLAN = {"name": "Todo List", "description": "A to-do list.", "kind": "web",
            "files": [{"path": "index.html", "purpose": "page"}, {"path": "style.css", "purpose": "css"}, {"path": "script.js", "purpose": "js"}]}
PY_PLAN = {"name": "calc", "description": "Adds numbers.", "kind": "python", "files": [{"path": "main.py", "purpose": "program"}, {"path": "test_main.py", "purpose": "tests"}]}
WEB = {"index.html": "<!doctype html><html><head><link rel='stylesheet' href='style.css'></head><body><h1>Todo</h1><script src='script.js'></script></body></html>",
       "style.css": "body { margin: 0; }", "script.js": "document.title = 'Todo';\n"}
MAIN_OK = "def add(a, b):\n    return a + b\n\nif __name__ == '__main__':\n    print(add(1, 2))\n"
TEST = "import unittest\nfrom main import add\n\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n"
PY = {"main.py": MAIN_OK, "test_main.py": TEST}

def blocks(files, fences=False):
    return "Here are the files:\n" + "".join(f"=== FILE: {p} ===\n{'```' + chr(10) if fences else ''}{c}{chr(10) + '```' if fences else ''}\n=== END ===\n" for p, c in files.items())

class PFake:
    def __init__(self, plan, *outputs, plan_error=None):
        self.plans = plan if isinstance(plan, list) else [plan]; self.outputs = list(outputs); self.plan_error = plan_error
        self.messages = []; self.plan_calls = 0; self.sent = None
    async def complete_json(self, model, messages, schema, **opts):
        self.plan_calls += 1
        if self.plan_error: raise ProviderError(self.plan_error)
        p = self.plans[min(self.plan_calls - 1, len(self.plans) - 1)]
        return p if isinstance(p, str) else json.dumps(p)
    async def stream_plain(self, model, messages, **opts):
        self.messages.append(messages); out = self.outputs.pop(0)
        if out == "hang": await asyncio.sleep(3600)
        for i in range(0, len(out), 40): yield out[i:i + 40]
    async def stream_chat(self, model, messages, **opts):
        self.sent = messages; yield StreamChunk("content", "ok")

class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); r = Path(self.tmp.name)
        self.store = ProjectStore(r / "ws" / "projects", r / "data" / "projects")
    def tearDown(self): self.tmp.cleanup()
    def build(self, fake, **kw):
        out = FactoryOutcome(); f = ProjectFactory(fake, "m", self.store, test_timeout=30, **kw)
        async def go(): return [u async for u in f.run("make something", out)]
        return out, asyncio.run(go())
    @staticmethod
    def last(ups):
        d = {}
        for i, st, summ, det, args in ups: d[i] = (st, summ)
        return d

class FactoryTests(Base):
    def test_web_project_first_try(self):
        out, ups = self.build(PFake(WEB_PLAN, blocks(WEB)))
        self.assertTrue(out.ok, out.summary_for_model); self.assertEqual(out.name, "todo-list"); l = self.last(ups)
        self.assertEqual([l[i][0] for i in range(1, 6)], ["done", "done", "done", "skipped", "done"]); self.assertEqual(ups[-1][4], {"project": "todo-list"})
        m = self.store.manifest("todo-list"); self.assertEqual((m["status"], m["kind"], m["entry"]), ("passing", "web", "index.html"))
        self.assertEqual({f["path"] for f in m["files"]}, set(WEB)); self.assertTrue((self.store.project_dir("todo-list") / "index.html").is_file())
        self.assertEqual(self.store.history("todo-list")[-1]["kind"], "create"); self.assertTrue(any("file(s) written" in u[2] for u in ups))
        self.assertIn("structurally", out.summary_for_model)
    def test_fenced_output_is_cleaned(self):
        out, ups = self.build(PFake(WEB_PLAN, blocks(WEB, fences=True))); self.assertTrue(out.ok)
        self.assertNotIn("```", (self.store.project_dir("todo-list") / "script.js").read_text())
    def test_python_project_runs_its_tests_in_the_sandbox(self):
        out, ups = self.build(PFake(PY_PLAN, blocks(PY)))
        self.assertTrue(out.ok, out.summary_for_model); self.assertIn("1 test(s) passed", self.last(ups)[4][1]); self.assertEqual(self.store.manifest("calc")["status"], "passing")
        kinds = [h["kind"] for h in self.store.history("calc")]; self.assertIn("test", kinds); self.assertIn("create", kinds)
    def test_repair_uses_the_real_failure_output_and_overwrites_only_the_fixed_file(self):
        bad = blocks({"main.py": "def add(a, b):\n    return a - b\n", "test_main.py": TEST}); fix = blocks({"main.py": MAIN_OK})
        fake = PFake(PY_PLAN, bad, fix); out, ups = self.build(fake)
        self.assertTrue(out.ok, out.summary_for_model); self.assertEqual(out.repairs, 1)
        repair_prompt = fake.messages[1][-1]["content"]; self.assertIn("AssertionError", repair_prompt); self.assertIn("return a - b", repair_prompt); self.assertIn("test_main.py", repair_prompt)
        self.assertEqual((self.store.project_dir("calc") / "main.py").read_text(), MAIN_OK); self.assertIn("after 1 repair", self.last(ups)[4][1])
    def test_static_scan_failure_is_repaired(self):
        evil = blocks({"main.py": "import subprocess\ndef add(a, b):\n    return a + b\n", "test_main.py": TEST})
        fake = PFake(PY_PLAN, evil, blocks({"main.py": MAIN_OK})); out, ups = self.build(fake)
        self.assertTrue(out.ok); self.assertIn("subprocess", fake.messages[1][-1]["content"])
    def test_missing_and_truncated_files_are_retried(self):
        fake = PFake(PY_PLAN, blocks({"main.py": MAIN_OK}) + "=== FILE: test_main.py ===\nimport unittest\nfrom ma", blocks({"test_main.py": TEST}))
        out, ups = self.build(fake); self.assertTrue(out.ok, out.summary_for_model); self.assertIn("test_main.py", fake.messages[1][-1]["content"]); self.assertIn("cut off", fake.messages[1][-1]["content"])
    def test_hostile_and_unplanned_files_are_never_written(self):
        text = blocks(WEB) + "=== FILE: ../evil.html ===\nx\n=== END ===\n=== FILE: extra.js ===\nvar x;\n=== END ===\n=== FILE: C:/Windows/x.js ===\nx\n=== END ===\n"
        out, ups = self.build(PFake(WEB_PLAN, text)); self.assertTrue(out.ok)
        self.assertEqual(sorted(p.name for p in self.store.project_dir("todo-list").iterdir()), ["index.html", "script.js", "style.css"]); self.assertFalse((self.store.project_dir("todo-list").parent / "evil.html").exists())
    def test_a_project_that_never_works_is_kept_and_flagged_honestly(self):
        bad = blocks({"main.py": "def add(a, b):\n    return 0\n", "test_main.py": TEST}); fake = PFake(PY_PLAN, bad, bad, bad)
        out, ups = self.build(fake); l = self.last(ups)
        self.assertFalse(out.ok); self.assertEqual(out.repairs, 2); self.assertEqual(l[4][0], "failed"); self.assertEqual(l[5][0], "done"); self.assertIn("with problems", l[5][1])
        self.assertEqual(self.store.manifest("calc")["status"], "failing"); self.assertIn("still has problems", out.summary_for_model)
        hist = self.store.history("calc"); self.assertFalse(next(h for h in hist if h["kind"] == "test")["ok"]); self.assertFalse(next(h for h in hist if h["kind"] == "create")["ok"])
    def test_no_usable_output_removes_the_empty_project(self):
        out, ups = self.build(PFake(PY_PLAN, "I cannot do that.", "Sorry.", "No."))
        self.assertFalse(out.ok); self.assertIsNone(out.name); self.assertEqual(self.store.list(), []); self.assertFalse(self.store.project_dir("calc").exists()); self.assertEqual(self.last(ups)[2][0], "failed")
    def test_plan_problems(self):
        out, ups = self.build(PFake([{"name": "x", "kind": "java", "files": []}, {"name": "x", "kind": "java", "files": []}], "unused"))
        self.assertFalse(out.ok); self.assertEqual(self.store.list(), []); self.assertEqual(self.last(ups)[1][0], "failed")
        out, ups = self.build(PFake(["not json", WEB_PLAN], blocks(WEB))); self.assertTrue(out.ok)   # one retry for a bad plan
        out, ups = self.build(PFake(WEB_PLAN, plan_error="Ollama down")); self.assertFalse(out.ok); self.assertIn("Ollama down", out.summary_for_model)
    def test_writer_timeout(self):
        out, ups = self.build(PFake(WEB_PLAN, "hang"), gen_timeout=0.1); self.assertFalse(out.ok); self.assertIn("longer than", out.summary_for_model + " ".join(u[3] for u in ups))
    def test_name_collisions_get_a_suffix(self):
        self.build(PFake(WEB_PLAN, blocks(WEB))); out, ups = self.build(PFake(WEB_PLAN, blocks(WEB))); self.assertEqual(out.name, "todo-list-2")
        self.assertEqual({m["name"] for m in self.store.list()}, {"todo-list", "todo-list-2"})

class ChatFlowTests(Base):
    def turn(self, fake, text, factory=True):
        pf = ProjectFactory(fake, "m", self.store, test_timeout=30).run if factory else None
        saved = []
        gen = run_agent_turn(provider=fake, model="m", user_text=text, history=[("user", text)], system_prompt="SYS", workspace=self.store.files_root,
                             registry=get_registry(), options={}, context_tokens=4096, think=None, save=lambda t: (saved.append(t), 1)[1],
                             project_factory=pf, meta=None)
        async def go(): return [x async for x in gen]
        ev = []
        for raw in asyncio.run(go()):
            e, d = raw.strip().split("\n", 1); ev.append((e[7:], json.loads(d[6:])))
        return ev
    def test_build_app_request_creates_a_project_and_the_answer_is_grounded(self):
        fake = PFake(WEB_PLAN, blocks(WEB)); ev = self.turn(fake, "Create a todo app in React")
        names = [e for e, _ in ev]; self.assertEqual(names[:2], ["planning", "plan"]); self.assertEqual(names[-2:], ["done", "run"])
        plan = [d for e, d in ev if e == "plan"][0]; self.assertEqual((plan["intent"], plan["planner"], len(plan["steps"])), ("build_app", "factory", 5))
        self.assertEqual([s["title"] for s in plan["steps"]][1], "Write the files"); run = [d for e, d in ev if e == "run"][0]
        self.assertEqual(run["status"], "completed"); self.assertEqual(run["steps"][-1]["args"], {"project": "todo-list"}); self.assertEqual(run["steps"][3]["status"], "skipped")
        last = fake.sent[-1]["content"]; self.assertIn("Created project 'todo-list'", last); self.assertIn("without one", last); self.assertEqual(fake.sent[0]["content"], "SYS")
    def test_without_a_factory_nothing_is_claimed(self):
        fake = PFake({"goal": "g", "steps": []}); 
        ev = self.turn(fake, "Create a todo app in React", factory=False); run = [d for e, d in ev if e == "run"]
        self.assertTrue(run); self.assertEqual(run[0]["status"], "blocked"); self.assertIn("Do NOT claim", fake.sent[-1]["content"]); self.assertNotIn("just ran", fake.sent[-1]["content"])

if __name__ == "__main__": unittest.main()
