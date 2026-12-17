import asyncio, json, os, sys, tempfile, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.agent.intent import classify_intent, named_paths
from app.agent.orchestrator import run_agent_turn, RunState, StepState
from app.agent.planner import Plan, PlanStep, ensure_named_files, fallback_plan, make_plan, parse_plan, sanitize_plan, workspace_snapshot
from app.agent.tools import get_registry
from app.services.base import ProviderError, StreamChunk

REG = get_registry()

def events(raw_list):
    out = []
    for raw in raw_list:
        ev, data = raw.strip().split("\n", 1)
        out.append((ev[7:], json.loads(data[6:])))
    return out

class WS(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
        (self.root / "notes.txt").write_text("The secret word is pineapple.", encoding="utf-8")
        (self.root / "src").mkdir(); (self.root / "src" / "app.py").write_text("print('hi')\n")
        (self.root / "blob.bin").write_bytes(b"\x00\x01\x02binary")
    def tearDown(self): self.tmp.cleanup()

class ActivityDetailTests(unittest.TestCase):
    def test_tool_source_and_test_report_are_not_truncated_to_generic_detail_limit(self):
        source = "# generated source\n" + "x = 1\n" * 3000
        source_step = StepState(2, "Write the code", None, {}, "done", output=source)
        tests_step = StepState(4, "Run the tests", None, {}, "done", output="{" + "x" * 20_000 + "}")
        self.assertEqual(source_step.update()["detail"], source)
        self.assertEqual(tests_step.update()["detail"], tests_step.output)

class ToolTests(WS):
    def run_tool(self, name, **args): return REG[name].execute(args, self.root)
    def test_list(self):
        r = self.run_tool("list_files")
        self.assertTrue(r.ok); self.assertIn("src/", r.output); self.assertIn("notes.txt", r.output)
        self.assertTrue(self.run_tool("list_files", path="src").ok)
        self.assertFalse(self.run_tool("list_files", path="nope").ok)
        self.assertFalse(self.run_tool("list_files", path="notes.txt").ok)
    def test_read(self):
        r = self.run_tool("read_file", path="notes.txt"); self.assertTrue(r.ok); self.assertIn("pineapple", r.output)
        self.assertFalse(self.run_tool("read_file").ok)
        self.assertFalse(self.run_tool("read_file", path="missing.txt").ok)
        b = self.run_tool("read_file", path="blob.bin"); self.assertFalse(b.ok); self.assertIn("binary", b.summary)
    def test_read_truncates(self):
        (self.root / "big.txt").write_text("x" * 200_000)
        r = self.run_tool("read_file", path="big.txt"); self.assertTrue(r.ok); self.assertIn("truncated", r.output); self.assertLess(len(r.output), 70_000)
    def test_find(self):
        r = self.run_tool("find_files", pattern="*.py"); self.assertIn("src/app.py", r.output)
        self.assertIn("notes.txt", self.run_tool("find_files", pattern="notes").output)
        self.assertIn("no matches", self.run_tool("find_files", pattern="*.zzz").output)
        self.assertFalse(self.run_tool("find_files").ok)
    def test_sandbox(self):
        for p in ["../x", "..\\x", "/etc/passwd", "C:\\Windows\\win.ini", "src/../../x"]:
            r = self.run_tool("read_file", path=p); self.assertFalse(r.ok, p); self.assertIn("Blocked", r.summary)
        self.assertFalse(self.run_tool("list_files", path="..").ok)
    def test_symlink_escape(self):
        outside = tempfile.TemporaryDirectory(); (Path(outside.name) / "secret.txt").write_text("top secret")
        try: (self.root / "link").symlink_to(outside.name, target_is_directory=True)
        except OSError: self.skipTest("symlinks unavailable")
        self.assertFalse(self.run_tool("read_file", path="link/secret.txt").ok)
        self.assertNotIn("secret.txt", self.run_tool("find_files", pattern="secret").output)  # walk does not follow links
        outside.cleanup()
    def test_arg_validation(self):
        self.assertFalse(REG["read_file"].execute({"path": 5}, self.root).ok)
        self.assertFalse(REG["read_file"].execute({"path": "a" * 300}, self.root).ok)
        self.assertFalse(REG["read_file"].execute({"path": "a\x00b"}, self.root).ok)

class IntentTests(unittest.TestCase):
    CASES = [
        ("Hi", "chat"), ("thanks!", "chat"), ("What is the capital of France?", "chat"),
        ("Write a Python function to reverse a string", "coding_help"),
        ("How do I build a todo app in React?", "coding_help"), ("How do I bake bread?", "chat"),
        ("Create a todo app in React", "build_app"), ("Build me a landing page for my bakery", "build_app"),
        ("make a dashboard for my sales", "build_app"), ("Create a tool that converts CSV to JSON", "build_tool"),
        ("Analyze sales.csv", "analyze_files"), ("what files are in my workspace?", "analyze_files"),
        ("read notes.txt and summarize it", "analyze_files"), ("What's in src/app.py?", "analyze_files"),
        ("organize my downloads folder", "organize_files"), ("update my project to add a login page", "modify_project"),
        ("Fix the error in main.py", "debug"), ("my code crashes with a TypeError", "coding_help"),
        ("automate my daily report every morning", "automate"),
        ("Create a Python file named second_largest.py in the ForgeAI workspace", "create_file"),
        ("Write a script file in my workspace", "create_file"),
        ("Execute the Python file in my workspace", "execute_code"),
        ("Run main.py in the workspace", "execute_code"),
        ("Create a pending execution proposal for this existing file in my workspace: phase6g_test/phase6g2_test.py", "execute_code"),
        ("Create a workspace file proposal for phase6g_test/new_script.py", "create_file"),
        ("Diagnose the failure in phase6g_test/failure_test.py\n\nDo not modify, create, replace, or delete any files. Only provide your diagnosis.", "debug"),
        ("Investigate the traceback in workspace/src/main.py. Do not edit the file.", "debug"),
        ("Repair the failing script phase6g_test/failure_test.py using its execution result", "repair_code"),
        ("Fix the broken file phase6g_test/example.py", "repair_code"),
        ("Explain what this does:\n```python\nprint(1)\n```", "coding_help"),
    ]
    def test_table(self):
        for text, want in self.CASES:
            self.assertEqual(classify_intent(text).intent, want, text)
    def test_planning_flag(self):
        self.assertFalse(classify_intent("Hi").needs_planning); self.assertTrue(classify_intent("Create a todo app").needs_planning)
    def test_named_paths(self):
        self.assertEqual(named_paths("compare a.csv with data/b.json and a.csv"), ["a.csv", "data/b.json"])

class PlannerTests(WS):
    def test_parse(self):
        good = json.dumps({"goal": "g", "steps": [{"title": "Read", "tool": "read_file", "path": "notes.txt"}, {"title": "Think", "tool": "none"},
                                                  {"title": "Bad", "tool": "rm_rf", "path": "/"}, {"title": "", "tool": "none"}, "junk"]})
        p = parse_plan(good, REG)
        self.assertEqual([(s.title, s.tool, s.args) for s in p.steps],
                         [("Read", "read_file", {"path": "notes.txt"}), ("Think", None, {}), ("Bad", None, {})])
        for bad in ["", "not json", "[]", '{"steps": []}', '{"steps": "x"}', '{"steps":[{"title":""}]}']:
            self.assertIsNone(parse_plan(bad, REG), bad)
        many = json.dumps({"goal": "g", "steps": [{"title": f"s{i}", "tool": "none"} for i in range(20)]})
        self.assertEqual(len(parse_plan(many, REG).steps), 6)
    def test_sanitize_drops_incomplete_and_duplicate_steps(self):
        plan = Plan("g", [PlanStep("Read the file"), PlanStep("Read it", "read_file", {}), PlanStep("Find", "find_files", {"path": "."}),
                          PlanStep("Read notes", "read_file", {"path": "notes.txt"}), PlanStep("Read notes again", "read_file", {"path": "notes.txt"}),
                          PlanStep("List", "list_files", {})])
        notes = sanitize_plan(plan, REG)
        self.assertEqual([s.title for s in plan.steps], ["Read the file", "Read notes", "List"])  # no-tool and list_files (no required args) stay
        self.assertEqual(len(notes), 3); self.assertIn("path", notes[0]); self.assertIn("pattern", notes[1]); self.assertIn("duplicate", notes[2])
    def test_make_plan_removes_the_bad_step_so_the_run_is_not_marked_partial(self):
        raw = json.dumps({"goal": "g", "steps": [{"title": "Read notes", "tool": "read_file", "path": "notes.txt"},
                                                {"title": "List files", "tool": "list_files"}, {"title": "Read the file", "tool": "read_file"},
                                                {"title": "Answer", "tool": "none"}]})
        plan, source, note = asyncio.run(make_plan(Fake(plan_json=raw), "m", "analyze_files", "read notes.txt", self.root, REG))
        self.assertEqual(source, "llm"); self.assertEqual([s.tool for s in plan.steps], ["read_file", "list_files", None]); self.assertIn("gave no path", note)
        plan, source, note = asyncio.run(make_plan(Fake(plan_json=json.dumps({"goal": "g", "steps": [{"title": "x", "tool": "read_file"}]})), "m", "analyze_files", "what is here", self.root, REG))
        self.assertEqual(source, "fallback")  # nothing usable left -> labelled basic plan
    def test_ensure_named_files(self):
        plan = Plan("g", [PlanStep("Answer")])
        ensure_named_files(plan, "summarize notes.txt and missing.csv", self.root, REG)
        self.assertEqual([(s.tool, s.args) for s in plan.steps], [("read_file", {"path": "notes.txt"}), (None, {})])
        ensure_named_files(plan, "summarize notes.txt", self.root, REG); self.assertEqual(len(plan.steps), 2)  # no duplicates
    def test_fallbacks(self):
        self.assertEqual(fallback_plan("analyze_files", "read notes.txt", self.root, REG).steps[0].tool, "read_file")
        self.assertEqual(fallback_plan("analyze_files", "what is here", self.root, REG).steps[0].tool, "list_files")
        self.assertTrue(all(s.tool is None for s in fallback_plan("build_app", "make an app", self.root, REG).steps))
    def test_snapshot(self):
        s = workspace_snapshot(self.root); self.assertIn("src/app.py", s); self.assertIn("notes.txt", s)
        with tempfile.TemporaryDirectory() as d: self.assertIn("empty", workspace_snapshot(Path(d)))

class Fake:
    def __init__(self, plan_json=None, plan_error=None, reply=("Hello", " world"), hang_in_answer=False):
        self.plan_json, self.plan_error, self.reply, self.hang = plan_json, plan_error, reply, hang_in_answer
        self.sent = None; self.plan_calls = 0
    async def complete_json(self, model, messages, schema, **opts):
        self.plan_calls += 1
        if self.plan_error == "timeout": await asyncio.sleep(3600)
        if self.plan_error: raise ProviderError(self.plan_error)
        return self.plan_json
    async def stream_chat(self, model, messages, **opts):
        self.sent = messages
        for i, t in enumerate(self.reply):
            yield StreamChunk("content", t)
            if self.hang and i == 0: await asyncio.sleep(3600)

class Saver:
    def __init__(self): self.saved = []; self.runs = []
    def save(self, text): self.saved.append(text); return 9 if text.strip() else None
    def on_run(self, state): self.runs.append(state)

class OrchestratorTests(WS):
    def turn(self, fake, text, saver, **kw):
        return run_agent_turn(provider=fake, model="m", user_text=text, history=[("user", text)], system_prompt="SYS",
                              workspace=self.root, registry=REG, options={}, context_tokens=4096, think=None,
                              save=saver.save, on_run=saver.on_run, meta={"title": "T"}, **kw)
    def collect(self, gen):
        async def go(): return [x async for x in gen]
        return events(asyncio.run(go()))

    def test_plain_chat_makes_no_plan_and_no_extra_model_call(self):
        f, s = Fake(), Saver()
        ev = self.collect(self.turn(f, "Hi", s))
        self.assertEqual([e for e, _ in ev], ["meta", "token", "token", "done"])
        self.assertEqual(f.plan_calls, 0); self.assertEqual(s.runs, []); self.assertEqual(s.saved, ["Hello world"])

    def test_analyze_runs_tools_and_feeds_results_to_the_answer(self):
        plan = json.dumps({"goal": "Read the notes", "steps": [{"title": "Read notes", "tool": "read_file", "path": "notes.txt"},
                                                              {"title": "Summarize", "tool": "none"}]})
        f, s = Fake(plan_json=plan), Saver()
        ev = self.collect(self.turn(f, "read notes.txt and tell me the secret word", s))
        names = [e for e, _ in ev]
        self.assertEqual(names, ["meta", "planning", "plan", "step", "step", "verify", "token", "token", "done", "run"])
        steps = [d for e, d in ev if e == "step"]
        self.assertEqual([x["status"] for x in steps], ["running", "done"]); self.assertIn("pineapple", steps[1]["detail"])
        self.assertEqual([d for e, d in ev if e == "verify"][0], {"passed": 1, "failed": 0, "blocked": 0, "total": 2})
        self.assertIn("pineapple", f.sent[-1]["content"]); self.assertIn("SYS", f.sent[0]["content"])
        final = [d for e, d in ev if e == "run"][0]
        self.assertEqual(final["status"], "completed"); self.assertEqual([x["status"] for x in final["steps"]], ["done", "done"])
        self.assertEqual(s.runs[-1].status, "completed")

    def test_failed_tool_is_reported_not_hidden(self):
        plan = json.dumps({"goal": "g", "steps": [{"title": "Read", "tool": "read_file", "path": "ghost.txt"}]})
        f, s = Fake(plan_json=plan), Saver()
        ev = self.collect(self.turn(f, "read ghost.txt please", s))
        self.assertEqual([d for e, d in ev if e == "step"][-1]["status"], "failed")
        self.assertIn("FAILED", f.sent[-1]["content"]); self.assertEqual(s.runs[-1].status, "failed")

    def test_path_traversal_attempt_is_blocked(self):
        plan = json.dumps({"goal": "g", "steps": [{"title": "Read", "tool": "read_file", "path": "../../etc/passwd"}]})
        f, s = Fake(plan_json=plan), Saver()
        ev = self.collect(self.turn(f, "read the file ../../etc/passwd", s))
        last = [d for e, d in ev if e == "step"][-1]
        self.assertEqual(last["status"], "failed"); self.assertIn("Blocked", last["summary"])

    def test_build_request_is_planned_but_marked_not_available(self):
        plan = json.dumps({"goal": "Todo app", "steps": [{"title": "Design", "tool": "none"}, {"title": "Write code", "tool": "none"}]})
        f, s = Fake(plan_json=plan), Saver()
        ev = self.collect(self.turn(f, "Create a todo app in React", s))
        run = [d for e, d in ev if e == "run"][0]
        self.assertEqual(run["status"], "blocked"); self.assertTrue(all(x["status"] == "blocked" for x in run["steps"]))
        self.assertIn("not available", run["note"].lower()); self.assertIn("Do NOT claim", f.sent[-1]["content"]); self.assertEqual(f.sent[0]["content"], "SYS")  # system prompt stays constant

    def test_file_creation_with_proposal_factory_submits_pending_proposal(self):
        f, s = Fake(), Saver()
        async def create_proposal(request):
            return {"id": "abc123", "path": "hello.py", "status": "pending", "content_preview": "print('hello')"}
        ev = self.collect(self.turn(f, "Create a Python file named hello.py in my workspace", s,
                                    proposal_factory=create_proposal))
        run = [d for e, d in ev if e == "run"][0]
        self.assertEqual(run["intent"], "create_file")
        self.assertEqual(run["status"], "completed")
        self.assertEqual(run["steps"][0]["status"], "done")
        self.assertIn("pending", f.sent[-1]["content"])
        self.assertIn("hello.py", f.sent[-1]["content"])
        self.assertIn("NOT written yet", f.sent[-1]["content"])

    def test_debug_uses_direct_evidence_without_planning_or_related_file_scan(self):
        f, saver = Fake(), Saver()
        async def evidence(request):
            return {"path": "phase6g_test/failure_test.py", "source": "raise ValueError('x')",
                    "latest_execution": {"status": "completed", "result": {"ok": False, "exit_code": 1}}}
        ev = self.collect(self.turn(f, "Diagnose the failure in phase6g_test/failure_test.py", saver,
                                    debug_factory=evidence))
        run = [d for e, d in ev if e == "run"][0]
        self.assertEqual(run["intent"], "debug")
        self.assertEqual(run["status"], "completed")
        self.assertEqual(f.plan_calls, 0)
        self.assertIn("exit_code", f.sent[-1]["content"])
        self.assertEqual([x["title"] for x in run["steps"]], ["Read source and latest execution result"])

    def test_repair_request_submits_replacement_proposal_without_applying_or_running(self):
        f, saver = Fake(), Saver()
        async def replacement(request):
            return {"id": "replace123", "path": "phase6g_test/failure_test.py", "operation": "replace", "status": "pending"}
        ev = self.collect(self.turn(f, "Repair the failing script phase6g_test/failure_test.py", saver,
                                    repair_factory=replacement))
        run = [d for e, d in ev if e == "run"][0]
        self.assertEqual(run["intent"], "repair_code")
        self.assertEqual(run["status"], "completed")
        self.assertEqual(run["steps"][0]["status"], "done")
        self.assertIn("replace123", f.sent[-1]["content"])
        self.assertIn("NOT been applied", f.sent[-1]["content"])
        self.assertEqual(f.plan_calls, 0)

    def test_python_execution_request_submits_pending_approval_proposal(self):
        f, saver = Fake(), Saver()
        async def create_execution(request):
            return {"id": "exec123", "path": "phase6g_test/test.py", "status": "pending",
                    "file_sha256": "abc", "argv": []}
        ev = self.collect(self.turn(f, "Run phase6g_test/test.py in my workspace", saver,
                                    execution_factory=create_execution))
        run = [d for e, d in ev if e == "run"][0]
        self.assertEqual(run["intent"], "execute_code")
        self.assertEqual(run["status"], "completed")
        self.assertEqual(run["steps"][0]["status"], "done")
        self.assertIn("exec123", f.sent[-1]["content"])
        self.assertIn("pending", f.sent[-1]["content"])
        self.assertIn("NOT been executed", f.sent[-1]["content"])

    def test_python_execution_request_without_factory_is_blocked(self):
        f, saver = Fake(), Saver()
        ev = self.collect(self.turn(f, "Run phase6g_test/test.py in my workspace", saver))
        run = [d for e, d in ev if e == "run"][0]
        self.assertEqual(run["intent"], "execute_code")
        self.assertEqual(run["status"], "blocked")
        self.assertIn("Do NOT claim", f.sent[-1]["content"])

    def test_file_creation_request_is_blocked_not_falsely_completed(self):
        plan = json.dumps({"goal": "Create a file", "steps": [
            {"title": "Create second_largest.py", "tool": "none"},
            {"title": "Run tests", "tool": "none"},
        ]})
        f, s = Fake(plan_json=plan), Saver()
        ev = self.collect(self.turn(f, "Create a Python file named second_largest.py in the ForgeAI workspace", s))
        run = [d for e, d in ev if e == "run"][0]
        self.assertEqual(run["intent"], "create_file")
        self.assertEqual(run["status"], "blocked")
        self.assertEqual([x["status"] for x in run["steps"]], ["blocked", "blocked"])
        self.assertTrue(all(x["status"] == "blocked" for x in run["steps"]))
        self.assertIn("Do NOT claim", f.sent[-1]["content"])
        self.assertIn("only general-purpose workspace tools", f.sent[-1]["content"])
        self.assertIn("list_files, read_file, and find_files", f.sent[-1]["content"])
        self.assertIn("Do not promise that the feature is coming", f.sent[-1]["content"])

    def test_pending_tool_step_is_never_marked_done_by_final_answer(self):
        state = RunState("analyze_files", "Read", "llm", steps=[
            StepState(1, "Read notes", "read_file", {"path": "notes.txt"}, "pending")
        ])
        state.finalize(answered=True)
        self.assertEqual(state.steps[0].status, "blocked")
        self.assertIn("Not executed", state.steps[0].summary)
        self.assertEqual(state.status, "blocked")

    def test_bad_planner_output_uses_labelled_fallback(self):
        for kw in ({"plan_json": "garbage"}, {"plan_error": "Ollama down"}):
            f, s = Fake(**kw), Saver()
            ev = self.collect(self.turn(f, "read notes.txt", s))
            plan = [d for e, d in ev if e == "plan"][0]
            self.assertEqual(plan["planner"], "fallback"); self.assertTrue(plan["note"]); self.assertEqual(plan["steps"][0]["tool"], "read_file")
            self.assertEqual(ev[-1][0], "run")

    def test_planner_timeout_falls_back(self):
        f, s = Fake(plan_error="timeout"), Saver()
        ev = self.collect(self.turn(f, "what files are in my workspace?", s, plan_timeout=0.05))
        plan = [d for e, d in ev if e == "plan"][0]; self.assertEqual(plan["planner"], "fallback"); self.assertIn("too long", plan["note"])

    def test_cancel_during_answer_keeps_partial_reply_and_records_run(self):
        plan = json.dumps({"goal": "g", "steps": [{"title": "Read", "tool": "read_file", "path": "notes.txt"}]})
        f, s = Fake(plan_json=plan, hang_in_answer=True), Saver()
        async def go():
            gen = self.turn(f, "read notes.txt", s)
            async for raw in gen:
                if raw.startswith("event: token"): break
            await gen.aclose()
        asyncio.run(go())
        self.assertEqual(s.saved, ["Hello"])          # partial answer persisted through the nested generator
        self.assertEqual(len(s.runs), 1); self.assertEqual(s.runs[0].status, "cancelled")
        self.assertEqual(s.runs[0].steps[0].status, "done")   # the finished tool step is still recorded

    def test_cancel_before_answer_marks_run_cancelled(self):
        plan = json.dumps({"goal": "g", "steps": [{"title": "Read", "tool": "read_file", "path": "notes.txt"}]})
        f, s = Fake(plan_json=plan), Saver()
        async def go():
            gen = self.turn(f, "read notes.txt", s)
            async for raw in gen:
                if raw.startswith("event: plan\n"): break
            await gen.aclose()
        asyncio.run(go())
        self.assertEqual(s.saved, []); self.assertEqual(s.runs[0].status, "cancelled")

if __name__ == "__main__": unittest.main()
