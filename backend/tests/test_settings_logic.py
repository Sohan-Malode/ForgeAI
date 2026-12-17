import asyncio, json, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.agent.orchestrator import run_agent_turn
from app.agent.project_context import describe_project, mentioned_projects
from app.agent.tools import get_registry
from app.core.config import Settings
from app.services.appsettings import Permissions, apply_settings, current_values, validate_update
from app.services.audit import AuditLog
from app.services.base import StreamChunk
from app.services.memory import MAX_NOTE_CHARS, decide, looks_secret, memory_block
from app.services.storage import dir_size

class SettingsTests(unittest.TestCase):
    def test_valid_updates(self):
        v, p, e = validate_update({"context_tokens": 8192, "default_model": "qwen3.5:4b", "ollama_url": "http://localhost:11434/"}, {"allow_memory": False}, False)
        self.assertEqual(e, []); self.assertEqual(v, {"context_tokens": 8192, "default_model": "qwen3.5:4b", "ollama_url": "http://localhost:11434"}); self.assertEqual(p, {"allow_memory": False})
        v, p, e = validate_update({"context_tokens": None}, {}, False); self.assertEqual((v, e), ({"context_tokens": None}, []))   # None = back to default
    def test_rejections(self):
        bad = [{"context_tokens": 10}, {"context_tokens": 99999}, {"context_tokens": "4096"}, {"context_tokens": True}, {"tool_run_timeout_s": 0}, {"default_model": "bad model!"}, {"default_model": ""},
               {"nope": 1}, {"ollama_url": "ftp://127.0.0.1"}, {"ollama_url": "http://user:pw@127.0.0.1:11434"}, {"ollama_url": "http://127.0.0.1:11434/api"}, {"ollama_url": "http://127.0.0.1:99999"},
               {"ollama_url": "javascript:alert(1)"}, {"ollama_url": 5}, {"ollama_url": "http://127.0.0.1:11434?x=1"}]
        for b in bad: self.assertTrue(validate_update(b, {}, False)[2], b)
        self.assertTrue(validate_update({}, {"allow_memory": "yes"}, False)[2]); self.assertTrue(validate_update({}, {"made_up": True}, False)[2])
    def test_remote_ollama_needs_the_permission(self):
        self.assertTrue(validate_update({"ollama_url": "http://192.168.1.20:11434"}, {}, False)[2]); self.assertTrue(validate_update({"ollama_url": "http://evil.example.com"}, {}, False)[2])
        self.assertEqual(validate_update({"ollama_url": "http://192.168.1.20:11434"}, {}, True)[2], [])
        self.assertEqual(validate_update({"ollama_url": "http://192.168.1.20:11434"}, {"allow_remote_ollama": True}, False)[2], [])   # granted in the same request
        self.assertTrue(validate_update({"ollama_url": "http://192.168.1.20:11434"}, {"allow_remote_ollama": False}, True)[2])        # revoked in the same request
        for ok in ["http://127.0.0.1:11434", "http://localhost:11434", "https://localhost"]: self.assertEqual(validate_update({"ollama_url": ok}, {}, False)[2], [], ok)
    def test_apply_keeps_everything_else(self):
        base = Settings(); s = apply_settings(base, {"context_tokens": 2048, "host": "0.0.0.0", "workspace_dir": "/x"})
        self.assertEqual(s.context_tokens, 2048); self.assertEqual(s.host, "127.0.0.1"); self.assertEqual(s.workspace_dir, base.workspace_dir)   # only editable keys apply
        self.assertEqual(current_values(s)["context_tokens"], 2048)
    def test_defaults(self):
        p = Permissions(); self.assertTrue(p.allow_tool_creation and p.allow_memory); self.assertFalse(p.allow_remote_ollama); self.assertFalse(p.allow_parallel_chats)   # several chats at once is opt-in

class AuditTests(unittest.TestCase):
    def test_record_recent_rotation_and_clear(self):
        with tempfile.TemporaryDirectory() as d:
            log = AuditLog(Path(d) / "sub" / "audit.jsonl", max_bytes=2000, keep=10)
            log.record("tool_approved", tool="a" * 500); self.assertEqual(log.recent()[0]["event"], "tool_approved"); self.assertEqual(len(log.recent()[0]["tool"]), 200)
            for i in range(100): log.record("tool_run", n=i)
            rows = log.recent(100); self.assertLess(len(rows), 60); self.assertEqual(rows[0]["n"], 99)   # newest first; old lines were rotated out (100 written)
            self.assertLessEqual(log.path.stat().st_size, 2200)
            log.clear(); self.assertEqual(log.recent(), [])
    def test_never_raises(self):
        import logging; logging.disable(logging.CRITICAL)
        try: AuditLog(Path("/proc/forgeai-nope/x.jsonl")).record("x", obj=object())   # unwritable path and unserialisable detail
        finally: logging.disable(logging.NOTSET)

class MemoryTests(unittest.TestCase):
    def test_decisions(self):
        for text, note in [("Remember that I prefer tabs over spaces", "I prefer tabs over spaces"), ("please remember: my project is called Atlas", "my project is called Atlas"), ("REMEMBER THAT the deadline is Friday.", "the deadline is Friday.")]:
            d = decide(text); self.assertEqual((d.kind, d.text), ("save", note), text)
        for text in ["Do you remember that day?", "Hi", "remember", "Remember that?", "I remember that I like tea", "remember when we built it"]: self.assertEqual(decide(text).kind, "none", text)
        self.assertEqual(len(decide("remember that " + "x " * 400).text), MAX_NOTE_CHARS)
    def test_secrets_are_refused(self):
        for text in ["remember that my password is hunter2", "remember: the api key is sk-abc", "remember that my card number is 4111111111111111", "remember that token A1b2C3d4E5f6G7h8I9j0K1l2M3n4O5p6Q7", "remember that my SSN is 123"]:
            self.assertEqual(decide(text).kind, "refuse", text); self.assertTrue(decide(text).reason)
        self.assertFalse(looks_secret("I like green tea and short answers"))
    def test_block(self):
        self.assertEqual(memory_block([]), ""); self.assertIn("- I prefer tabs", memory_block(["I prefer tabs"]))

class ProjectContextTests(unittest.TestCase):
    def test_mentions_and_description(self):
        names = ["todo-app", "crumb-bakery", "calc"]
        self.assertEqual(mentioned_projects("Add dark mode to the todo-app please", names), ["todo-app"]); self.assertEqual(mentioned_projects("fix my Crumb Bakery site", names), ["crumb-bakery"])
        self.assertEqual(mentioned_projects("a calculator", names), []); self.assertEqual(mentioned_projects("todo-app-2", names), []); self.assertEqual(mentioned_projects("todo app and calc", names), ["todo-app", "calc"])
        self.assertEqual(len(mentioned_projects("todo-app crumb-bakery calc", names)), 2)
        d = describe_project({"name": "calc", "kind": "python", "status": "passing", "description": "Adds.", "files": [{"path": "main.py"}]}); self.assertIn("Python program", d); self.assertIn("main.py", d); self.assertIn("workspace/projects/calc", d)

class StorageTests(unittest.TestCase):
    def test_sizes_skip_symlinks(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as out:
            root = Path(d); (root / "a.txt").write_bytes(b"x" * 100); (root / "s").mkdir(); (root / "s" / "b.txt").write_bytes(b"y" * 50); Path(out, "big").write_bytes(b"z" * 5000)
            try: (root / "link").symlink_to(out, target_is_directory=True)
            except OSError: pass
            self.assertEqual(dir_size(root), 150); self.assertEqual(dir_size(root / "a.txt"), 100); self.assertEqual(dir_size(root / "missing"), 0)

class Fake:
    def __init__(self): self.sent = None
    async def complete_json(self, model, messages, schema, **o): return json.dumps({"goal": "g", "steps": [{"title": "Design", "tool": "none"}]})
    async def stream_chat(self, model, messages, **o): self.sent = messages; yield StreamChunk("content", "ok")

class DisabledAndNotes(unittest.TestCase):
    def turn(self, text, **kw):
        fake = Fake(); ran = []
        async def factory(req, outcome): ran.append(1); yield (1, "done", "x", "", None)
        gen = run_agent_turn(provider=fake, model="m", user_text=text, history=[("user", text)], system_prompt="SYS", workspace=Path("."), registry=get_registry(), options={},
                             context_tokens=4096, think=None, save=lambda t: 1, tool_factory=factory, project_factory=factory, **kw)
        async def go(): return [x async for x in gen]
        ev = []
        for raw in asyncio.run(go()): e, d = raw.strip().split("\n", 1); ev.append((e[7:], json.loads(d[6:])))
        return fake, ev, ran
    def test_a_disabled_capability_is_planned_explained_and_never_run(self):
        for text, intent in [("Create a tool that counts words", "build_tool"), ("Build a landing page for my bakery", "build_app")]:
            fake, ev, ran = self.turn(text, disabled={intent: "Turned off in Settings (Permissions)."})
            run = [d for e, d in ev if e == "run"][0]
            self.assertEqual(ran, [], intent); self.assertEqual(run["status"], "blocked"); self.assertIn("Turned off in Settings", run["note"]); self.assertEqual(run["planner"], "llm")
            last = fake.sent[-1]["content"]; self.assertIn("turned this capability off", last); self.assertNotIn("not available yet", last.lower()); self.assertNotIn("Phases 4-5", run["note"])
    def test_enabled_capabilities_still_run(self):
        fake, ev, ran = self.turn("Create a tool that counts words", disabled={"build_app": "off"}); self.assertEqual(ran, [1])
    def test_turn_notes_reach_the_model_and_system_prompt_stays_constant(self):
        fake, ev, ran = self.turn("Hi there", turn_notes=['Saved to memory: "I prefer tabs". Confirm this briefly.', "Project 'calc' (Python program)."])
        last = fake.sent[-1]["content"]; self.assertIn("Context for this turn", last); self.assertIn("I prefer tabs", last); self.assertIn("Project 'calc'", last); self.assertEqual(fake.sent[0]["content"], "SYS")

if __name__ == "__main__": unittest.main()
