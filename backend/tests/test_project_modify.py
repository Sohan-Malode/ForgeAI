import asyncio, json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.agent.intent import classify_intent
from app.agent.orchestrator import run_agent_turn
from app.agent.project_context import resolve_focus_project
from app.agent.tools import get_registry
from app.projects.factory import ProjectFactory
from app.projects.store import ProjectStore
from app.toolkit.factory import FactoryOutcome
from tests.test_project_factory import MAIN_OK, PFake, PY, TEST, WEB, blocks


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); r = Path(self.tmp.name)
        self.store = ProjectStore(r / "ws" / "projects", r / "data" / "projects")
    def tearDown(self): self.tmp.cleanup()
    def make(self, name, kind, files):
        self.store.create(name, description="demo", kind=kind, request="r", model="m", files=[{"path": p, "purpose": ""} for p in files])
        for p, c in files.items(): self.store.write_file(name, p, c)
        self.store.refresh_files(name); self.store.update(name, status="passing", entry="index.html" if kind == "web" else "main.py")
    def edit(self, fake, name, request="change it", **kw):
        out = FactoryOutcome(); f = ProjectFactory(fake, "m", self.store, test_timeout=30, **kw)
        async def go(): return [u async for u in f.modify(name, request, out)]
        return out, asyncio.run(go())


class ModifyTests(Base):
    def test_a_web_project_is_edited_in_place_and_the_old_version_is_kept(self):
        self.make("shop", "web", WEB)
        new_css = "body { margin: 0; background: #123; }\n"
        fake = PFake(None, blocks({"style.css": new_css}))
        out, ups = self.edit(fake, "shop", "make the background dark blue")
        self.assertTrue(out.ok, out.summary_for_model); self.assertEqual(ups[-1][4], {"project": "shop"})
        self.assertEqual((self.store.project_dir("shop") / "style.css").read_text(), new_css)
        self.assertEqual((self.store.project_dir("shop") / "index.html").read_text(), WEB["index.html"])   # untouched
        h = self.store.history("shop")[0]; self.assertEqual(h["kind"], "modify"); self.assertEqual(h["details"]["changed"], ["style.css"])
        backup = self.store.meta_dir("shop") / "backups" / h["details"]["backup"] / "style.css"; self.assertEqual(backup.read_text(), WEB["style.css"])
        sent = fake.messages[0][1]["content"]; self.assertIn("=== FILE: style.css ===", sent); self.assertIn("make the background dark blue", sent)
        self.assertEqual(self.store.manifest("shop")["status"], "passing"); self.assertIn("style.css", out.summary_for_model)
    def test_new_files_may_be_added_but_unknown_or_unshown_paths_are_ignored(self):
        self.make("shop", "web", WEB)
        about = "<!doctype html><html><head></head><body><h1>About</h1></body></html>"
        out, _ = self.edit(PFake(None, blocks({"about.html": about, "evil.py": "print(1)", "notes.exe": "x"})), "shop", "add an about page")
        self.assertTrue(out.ok, out.summary_for_model)
        self.assertTrue((self.store.project_dir("shop") / "about.html").is_file()); self.assertFalse((self.store.project_dir("shop") / "evil.py").exists())
        self.assertEqual(self.store.history("shop")[0]["details"]["added"], ["about.html"])
    def test_a_python_change_is_tested_and_repaired_with_the_real_failure(self):
        self.make("calc", "python", PY)
        bad = "def add(a, b):\n    return a - b\n"
        fake = PFake(None, blocks({"main.py": bad}), blocks({"main.py": MAIN_OK}))
        out, ups = self.edit(fake, "calc", "change add"); self.assertTrue(out.ok, out.summary_for_model); self.assertEqual(out.repairs, 1)
        self.assertEqual((self.store.project_dir("calc") / "main.py").read_text(), MAIN_OK); self.assertIn("The unit tests failed", fake.messages[1][1]["content"])
    def test_a_change_that_breaks_a_working_project_is_rolled_back(self):
        self.make("calc", "python", PY)
        bad = blocks({"main.py": "def add(a, b):\n    return a - b\n"})
        out, ups = self.edit(PFake(None, bad, bad, bad), "calc", "break it")
        self.assertFalse(out.ok); self.assertIn("undone", out.summary_for_model)
        self.assertEqual((self.store.project_dir("calc") / "main.py").read_text(), MAIN_OK)
        self.assertEqual(self.store.manifest("calc")["status"], "passing"); self.assertTrue(self.store.history("calc")[0]["details"]["rolled_back"])
    def test_no_usable_output_changes_nothing(self):
        self.make("shop", "web", WEB)
        out, ups = self.edit(PFake(None, "I cannot do that", "still no", "nope"), "shop", "do something")
        self.assertFalse(out.ok); self.assertIn("unchanged", out.summary_for_model)
        self.assertEqual((self.store.project_dir("shop") / "style.css").read_text(), WEB["style.css"])
    def test_missing_project(self):
        out, ups = self.edit(PFake(None), "ghost"); self.assertFalse(out.ok); self.assertEqual(ups[0][0], 1)


class RoutingTests(unittest.TestCase):
    def test_with_a_project_in_focus_changes_are_edits_and_new_builds_are_builds(self):
        for text in ["make the header blue", "Update the website to add a menu", "add a contact page", "can you change the font?", "please fix the button",
                     "Make the cafe site darker", "change the title to Cofe",
                     "In the cofe project, change the page background colour to dark blue and the text to white", "On the cofe site I want the header replaced with a logo"]:
            self.assertEqual(classify_intent(text, "cofe").intent, "modify_project", text)
        for text in ["Create a todo app", "build me a new website for a bakery", "make a calculator app"]:
            self.assertEqual(classify_intent(text, "cofe").intent, "build_app", text)
        for text in ["how do I change the font in CSS?", "what is a closure?", "thanks, that looks great", "show me an example of a button", "I use Python to set up my notes", "use python for this"]:
            self.assertNotEqual(classify_intent(text, "cofe").intent, "modify_project", text)
    def test_without_a_project_nothing_changes(self):
        self.assertEqual(classify_intent("make the header blue").intent, "chat"); self.assertEqual(classify_intent("Create a todo app").intent, "build_app")
    def test_focus_resolution(self):
        ms = [{"name": "cofe", "created_at": "2026-01-02"}, {"name": "todo-list", "created_at": "2026-01-01"}]
        self.assertEqual(resolve_focus_project("fix the todo list header", [], ms), "todo-list")          # named now
        self.assertEqual(resolve_focus_project("make it blue", ["I built todo-list for you"], ms), "todo-list")   # named earlier in the chat
        self.assertEqual(resolve_focus_project("change the header color", [], ms), "cofe")                # newest, edit-like with a project noun
        self.assertEqual(resolve_focus_project("In the project, change the colours", [], ms), "cofe"); self.assertIsNone(resolve_focus_project("show me an example of a button", [], ms))
        self.assertIsNone(resolve_focus_project("add 2 and 3", [], ms)); self.assertIsNone(resolve_focus_project("what is python?", [], ms))
        self.assertIsNone(resolve_focus_project("change the header color", [], []))
        ms[1]["updated_at"] = "2026-02-01"; self.assertEqual(resolve_focus_project("change the header color", [], ms), "todo-list")   # most recently changed wins


class ChatFlowTests(Base):
    def test_a_change_request_edits_the_project_and_the_answer_is_grounded(self):
        self.make("cofe", "web", WEB)
        fake = PFake(None, blocks({"style.css": "body { color: red; }\n"}))
        mf = ProjectFactory(fake, "m", self.store, test_timeout=30)
        text = "Update the website to use red text"; saved = []
        gen = run_agent_turn(provider=fake, model="m", user_text=text, history=[("user", text)], system_prompt="SYS", workspace=self.store.files_root,
                             registry=get_registry(), options={}, context_tokens=4096, think=None, save=lambda t: (saved.append(t), 1)[1],
                             modify_factory=lambda r, o: mf.modify("cofe", r, o), focus_project="cofe", meta=None)
        async def go(): return [x async for x in gen]
        ev = []
        for raw in asyncio.run(go()):
            e, d = raw.strip().split("\n", 1); ev.append((e[7:], json.loads(d[6:])))
        plan = [d for e, d in ev if e == "plan"][0]; self.assertEqual((plan["intent"], plan["planner"]), ("modify_project", "factory"))
        self.assertEqual([s["title"] for s in plan["steps"]][:2], ["Read the project", "Write the changes"])
        run = [d for e, d in ev if e == "run"][0]; self.assertEqual(run["status"], "completed")
        self.assertIn("Modified project 'cofe'", fake.sent[-1]["content"]); self.assertNotIn("cannot execute yet", fake.sent[-1]["content"])
        self.assertIn("body { color: red; }", (self.store.project_dir("cofe") / "style.css").read_text())
    def test_without_the_ability_agent_explains_that_modification_is_unavailable(self):
        fake = PFake(None); text = "Update the project files"
        gen = run_agent_turn(provider=fake, model="m", user_text=text, history=[("user", text)], system_prompt="SYS", workspace=self.store.files_root,
                             registry=get_registry(), options={}, context_tokens=4096, think=None, save=lambda t: 1, meta=None)
        async def go(): return [x async for x in gen]
        asyncio.run(go())
        answer = fake.sent[-1]["content"].lower()
        self.assertIn("the requested operation is not available", answer)
        self.assertIn("do not claim that files were created, changed, saved, executed, or verified", answer)


if __name__ == "__main__":
    unittest.main()
