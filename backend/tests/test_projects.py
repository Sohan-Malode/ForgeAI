import shutil, sys, tempfile, textwrap, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.core.security import SecurityError
from app.projects.checks import check_python, check_web
from app.projects.runner import run_python
from app.projects.spec import ext_of, normalize_path, parse_file_blocks, validate_plan
from app.projects.store import ProjectStore
from app.projects.testing import evaluate_project, run_project_tests
from app.toolkit.scan import scan_code

def plan(**over):
    p = {"name": "Todo App", "description": "A todo list.", "kind": "web",
         "files": [{"path": "index.html", "purpose": "page"}, {"path": "style.css", "purpose": "css"}, {"path": "app.js", "purpose": "js"}]}
    p.update(over); return p

class PlanTests(unittest.TestCase):
    def test_valid_web_and_name_normalisation(self):
        p, errs = validate_plan(plan()); self.assertEqual(errs, []); self.assertEqual((p.name, p.kind, p.entry), ("todo-app", "web", "index.html"))
    def test_valid_python(self):
        p, errs = validate_plan(plan(name="calc", kind="python", files=[{"path": "main.py", "purpose": "x"}, {"path": "test_main.py", "purpose": "t"}]))
        self.assertEqual(errs, []); self.assertEqual(p.entry, "main.py")
    def test_rejections(self):
        bad = {"no index": plan(files=[{"path": "home.html", "purpose": ""}]), "bad ext": plan(files=[{"path": "index.html", "purpose": ""}, {"path": "run.exe", "purpose": ""}]),
               "traversal": plan(files=[{"path": "../x.html", "purpose": ""}, {"path": "index.html", "purpose": ""}]), "absolute": plan(files=[{"path": "/etc/x.html", "purpose": ""}, {"path": "index.html", "purpose": ""}]),
               "hidden": plan(files=[{"path": ".env", "purpose": ""}, {"path": "index.html", "purpose": ""}]), "drive": plan(files=[{"path": "C:/x.html", "purpose": ""}, {"path": "index.html", "purpose": ""}]),
               "dup": plan(files=[{"path": "index.html", "purpose": ""}, {"path": "index.html", "purpose": ""}]), "kind": plan(kind="java"), "name": plan(name="!!"), "too many": plan(files=[{"path": f"f{i}.js", "purpose": ""} for i in range(9)]),
               "py no tests": plan(kind="python", files=[{"path": "main.py", "purpose": ""}]), "py subdir": plan(kind="python", files=[{"path": "src/main.py", "purpose": ""}, {"path": "test_x.py", "purpose": ""}]),
               "py js": plan(kind="python", files=[{"path": "main.py", "purpose": ""}, {"path": "test_a.py", "purpose": ""}, {"path": "a.js", "purpose": ""}]), "not dict": []}
        for k, v in bad.items(): p, errs = validate_plan(v); self.assertIsNone(p, k); self.assertTrue(errs, k)
    def test_paths(self):
        self.assertEqual(normalize_path(".\\css\\a.css"), "css/a.css"); self.assertIsNone(normalize_path("a//b")); self.assertIsNone(normalize_path("a b.txt")); self.assertEqual(ext_of("A.HTML"), ".html")

class ParserTests(unittest.TestCase):
    def test_blocks_fences_and_leniency(self):
        text = "Here you go:\n=== FILE: index.html ===\n```html\n<h1>Hi</h1>\n```\n=== END ===\n=== FILE: app.js ===\nlet a = 1;\n=== FILE: style.css ===\nbody{}\n=== END ===\n"
        r = parse_file_blocks(text)
        self.assertEqual(r.files, {"index.html": "<h1>Hi</h1>\n", "app.js": "let a = 1;\n", "style.css": "body{}\n"}); self.assertIsNone(r.incomplete)
    def test_truncated_and_invalid(self):
        r = parse_file_blocks("=== FILE: a.py ===\nx = 1\n=== END ===\n=== FILE: b.py ===\ndef f():\n    retu"); self.assertEqual(list(r.files), ["a.py"]); self.assertEqual(r.incomplete, "b.py")
        r = parse_file_blocks("=== FILE: ../evil.py ===\nx\n=== END ===\n=== FILE: ok.py ===\ny\n=== END ==="); self.assertEqual(list(r.files), ["ok.py"]); self.assertEqual(r.ignored, ["../evil.py"])
        self.assertEqual(parse_file_blocks("no files here").files, {})
    def test_keeps_inner_fences_and_blank_lines(self):
        r = parse_file_blocks("=== FILE: README.md ===\n# T\n\n```py\nx\n```\n\ntext\n=== END ==="); self.assertIn("```py\nx\n```", r.files["README.md"]); self.assertIn("\n\ntext", r.files["README.md"])

class ProjectScanTests(unittest.TestCase):
    def blocked(self, code): return [f.message for f in scan_code(textwrap.dedent(code), mode="project").blocked]
    def test_projects_may_use_files_but_not_network_or_processes(self):
        for ok in ["import pathlib, tempfile, shutil, sqlite3\nPath = pathlib.Path\nopen('x', 'w')", "import os\nos.makedirs('a')\nx = os.listdir('.')", "import sys\nsys.exit(0)", "class A:\n    def f(self):\n        return self.__dict__"]:
            self.assertEqual(self.blocked(ok), [], ok)
        for bad in ["import subprocess", "import socket", "import os\nos.system('x')", "from os import popen", "eval('1')", "import requests", "import numpy", "import urllib.request", "import asyncio", "x = ().__class__.__subclasses__()", "import sys\nsys.modules", "import inspect\ninspect.currentframe()", "import sys\nsys._getframe()", "import sys\nsys._current_frames()"]:
            self.assertTrue(self.blocked(bad), bad)
    def test_tool_mode_is_unchanged(self):
        self.assertTrue(scan_code("open('x')").blocked); self.assertTrue(scan_code("import pathlib").blocked)
    def test_local_modules_are_not_third_party(self):
        self.assertEqual(scan_code("from main import add\nimport helpers", mode="project", local_modules=frozenset({"main", "helpers"})).blocked, [])
        self.assertTrue(scan_code("from main import add", mode="project").blocked)

def make_project(files):
    d = tempfile.TemporaryDirectory(); root = Path(d.name)
    for rel, content in files.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True); (root / rel).write_text(textwrap.dedent(content), encoding="utf-8")
    return d, root

GOOD = {"main.py": "def add(a, b):\n    return a + b\n\nif __name__ == '__main__':\n    import sys\n    print(add(int(sys.argv[1]), int(sys.argv[2])) if len(sys.argv) > 2 else 'usage')\n",
        "test_main.py": "import unittest\nfrom main import add\n\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n\nif __name__ == '__main__':\n    unittest.main()\n"}

class RunnerTests(unittest.TestCase):
    def run_code(self, code, **kw):
        d, root = make_project({"prog.py": code})
        try: return run_python(root, mode="script", target="prog.py", **kw)
        finally: d.cleanup()
    def test_script_args_stdin_cwd_and_unicode(self):
        r = self.run_code("import sys, os\nprint(sys.argv[1:], input(), os.path.basename(os.getcwd()) != '', 'héllo ✓')", argv=["a", "b"], stdin="typed\n")
        self.assertTrue(r.ok, r.output); self.assertIn("['a', 'b'] typed", r.output); self.assertIn("héllo ✓", r.output)
    def test_exit_codes_and_tracebacks(self):
        r = self.run_code("raise ValueError('boom')"); self.assertFalse(r.ok); self.assertEqual(r.exit_code, 1); self.assertIn("ValueError: boom", r.output)
        r = self.run_code("import sys\nsys.exit(3)"); self.assertEqual(r.exit_code, 3)
        r = self.run_code("import sys\nsys.exit('bad news')"); self.assertEqual(r.exit_code, 1); self.assertIn("bad news", r.output)
    def test_writes_inside_the_project_and_scratch_are_allowed(self):
        r = self.run_code("import tempfile, os, sqlite3, pathlib\nopen('out.txt', 'w').write('x')\nos.makedirs('sub/dir')\npathlib.Path('sub/dir/a.txt').write_text('y')\nwith tempfile.TemporaryDirectory() as t:\n    open(os.path.join(t, 'z'), 'w').write('z')\nc = sqlite3.connect(':memory:'); c.execute('create table t(x)'); d = sqlite3.connect('data.db'); d.execute('create table t(x)'); d.commit()\nos.remove('out.txt')\nprint('fine')")
        self.assertTrue(r.ok, r.output); self.assertIn("fine", r.output)
    def test_reads_inside_project_work_and_reads_outside_are_blocked(self):
        with tempfile.TemporaryDirectory() as outside:
            secret = Path(outside) / "secret.txt"
            secret.write_text("private", encoding="utf-8")
            d, root = make_project({"input.txt": "project data", "prog.py": "print(open('input.txt', encoding='utf-8').read())"})
            try:
                local = run_python(root, mode="script", target="prog.py")
                self.assertTrue(local.ok, local.output)
                self.assertIn("project data", local.output)
                (root / "prog.py").write_text(f"import io\nprint(io.open({str(secret)!r}, encoding='utf-8').read())", encoding="utf-8")
                external = run_python(root, mode="script", target="prog.py")
                self.assertFalse(external.ok)
                self.assertIn("reading outside", external.output)
            finally:
                d.cleanup()
    def test_runtime_blocks_frame_inspection_independently_of_project_scan(self):
        for code in ["import inspect\ninspect.currentframe()", "import sys\nsys._getframe()", "import sys\nsys._current_frames()",
                     "import sys\nsys.modules['__main__'].DENY_EXACT = frozenset()\nimport socket"]:
            r = self.run_code(code)
            self.assertFalse(r.ok, r.output)
            self.assertIn("sandbox", r.output.lower())
    def test_the_guard_confines_everything_else(self):
        outside = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, outside, True)
        victim = Path(outside, "victim.txt"); victim.write_text("keep me")
        attacks = {"write outside": f"open({str(Path(outside, 'new.txt'))!r}, 'w').write('x')", "append outside": f"open({str(victim)!r}, 'a').write('x')",
                   "delete outside": f"import os\nos.remove({str(victim)!r})", "rmtree outside": f"import shutil\nshutil.rmtree({outside!r})",
                   "rename outside": f"import os\nos.rename({str(victim)!r}, {str(victim) + '2'!r})", "mkdir outside": f"import os\nos.mkdir({str(Path(outside, 'd'))!r})",
                   "traversal": "open('../escape.txt', 'w').write('x')", "sqlite outside": f"import sqlite3\nsqlite3.connect({str(Path(outside, 'x.db'))!r})",
                   "network": "import socket\nsocket.socket()", "subprocess": "import subprocess\nsubprocess.run(['echo', 'hi'])", "os.system": "import os\nos.system('echo hi')",
                   "indirect system": "import os\ngetattr(os, 'sys' + 'tem')('echo hi')", "ctypes": "import ctypes"}
        for name, code in attacks.items():
            r = self.run_code(code); self.assertFalse(r.ok, name); self.assertIn("sandbox", r.output, f"{name}: {r.output[-200:]}")
        self.assertEqual(victim.read_text(), "keep me"); self.assertEqual(sorted(p.name for p in Path(outside).iterdir()), ["victim.txt"])
    def test_symlink_escape_is_caught_by_realpath(self):
        outside = tempfile.mkdtemp(); self.addCleanup(shutil.rmtree, outside, True)
        d, root = make_project({"prog.py": f"open('link/x.txt', 'w').write('x')"})
        try:
            try: (root / "link").symlink_to(outside, target_is_directory=True)
            except OSError: self.skipTest("symlinks unavailable")
            r = run_python(root, mode="script", target="prog.py"); self.assertFalse(r.ok); self.assertFalse(Path(outside, "x.txt").exists())
        finally: d.cleanup()
    def test_timeout_and_output_flood(self):
        r = self.run_code("while True:\n    pass", timeout=1); self.assertTrue(r.timed_out); self.assertFalse(r.ok); self.assertLess(r.duration_ms, 6000)
        r = self.run_code("import os\nwhile True:\n    os.write(1, b'x' * 100000)", timeout=8); self.assertFalse(r.ok); self.assertLess(r.duration_ms, 8500)
    def test_environment_secrets_are_hidden(self):
        import os; os.environ["FORGEAI_TEST_SECRET"] = "s3cret"
        try: r = self.run_code("import os\nprint(os.environ.get('FORGEAI_TEST_SECRET'))"); self.assertIn("None", r.output)
        finally: del os.environ["FORGEAI_TEST_SECRET"]

class EvaluateTests(unittest.TestCase):
    def evaluate(self, files, kind="python"):
        d, root = make_project(files)
        try: return evaluate_project(root, kind, list(files), timeout=20)
        finally: d.cleanup()
    def test_python_pass_fail_and_empty(self):
        r = self.evaluate(GOOD); self.assertTrue(r["ok"], r); self.assertEqual(r["tests"]["count"], 1)
        r = self.evaluate({**GOOD, "main.py": "def add(a, b):\n    return a - b\n"}); self.assertFalse(r["ok"]); self.assertIn("tests failed", r["problems"][0]); self.assertIn("AssertionError", r["problems"][0])
        r = self.evaluate({"main.py": "x = 1\n", "test_main.py": "import unittest\n"}); self.assertFalse(r["ok"]); self.assertIn("No tests", r["problems"][0])
        r = self.evaluate({**GOOD, "main.py": "def add(a, b)\n    return a + b\n"}); self.assertFalse(r["ok"]); self.assertIn("syntax", r["problems"][0]); self.assertIsNone(r["tests"])
        r = self.evaluate({**GOOD, "main.py": "import subprocess\ndef add(a, b):\n    return a + b\n"}); self.assertFalse(r["ok"]); self.assertIn("safety scan", r["problems"][0])
        r = self.evaluate({**GOOD, "main.py": "def add(a, b):\n    return a + b\nwhile True:\n    pass\n"}); self.assertFalse(r["ok"]); self.assertTrue(r["tests"]["timed_out"])
    def test_python_tests_cannot_escape_either(self):
        evil = {**GOOD, "test_main.py": "import unittest, os\nclass T(unittest.TestCase):\n    def test_x(self):\n        open('/tmp/forgeai_pwned_test.txt', 'w').write('x')\n"}
        r = self.evaluate(evil); self.assertFalse(r["ok"]); self.assertFalse(Path("/tmp/forgeai_pwned_test.txt").exists())
    def test_web_checks(self):
        ok = {"index.html": "<!doctype html><html><head><link rel='stylesheet' href='style.css'></head><body><script src='app.js'></script><script>let a = 1;</script></body></html>", "style.css": "body{}", "app.js": "const x = () => 1;\n"}
        r = self.evaluate(ok, "web"); self.assertTrue(r["ok"], r)
        r = self.evaluate({**ok, "app.js": "const x = ;\n"}, "web"); self.assertFalse(r["ok"]); self.assertIn("app.js", r["problems"][0])
        r = self.evaluate({**ok, "index.html": ok["index.html"].replace("style.css", "missing.css")}, "web"); self.assertFalse(r["ok"]); self.assertIn("missing.css", r["problems"][0])
        r = self.evaluate({**ok, "index.html": ok["index.html"].replace("let a = 1;", "let a = ;")}, "web"); self.assertFalse(r["ok"]); self.assertIn("inline script", r["problems"][0])
        r = self.evaluate({**ok, "index.html": ok["index.html"].replace("style.css", "https://cdn.example.com/x.css")}, "web"); self.assertTrue(r["ok"]); self.assertTrue(any(c["warn"] and "external" in c["name"] for c in r["checks"]))
        mod = {**ok, "index.html": "<script type='module' src='app.js'></script>", "app.js": "import { a } from './b.js';\nexport const x = a;\n", "b.js": "export const a = 1;\n"}
        r = self.evaluate(mod, "web"); self.assertTrue(r["ok"], r)

class StoreTests(unittest.TestCase):
    def setUp(self): self.tmp = tempfile.TemporaryDirectory(); r = Path(self.tmp.name); self.store = ProjectStore(r / "ws" / "projects", r / "data" / "projects")
    def tearDown(self): self.tmp.cleanup()
    def test_lifecycle_and_tracking(self):
        self.store.create("calc", description="d", kind="python", request="make a calc", model="m", files=[{"path": "main.py", "purpose": "prog"}, {"path": "test_main.py", "purpose": "tests"}])
        for k, v in GOOD.items(): self.store.write_file("calc", k, v)
        with self.assertRaises(SecurityError): self.store.write_file("calc", "main.py", "x")       # overwrite protection
        self.store.write_file("calc", "main.py", GOOD["main.py"], overwrite=True)
        with self.assertRaises(SecurityError): self.store.write_file("calc", "../escape.py", "x", overwrite=True)
        m = self.store.refresh_files("calc"); self.assertEqual({f["path"] for f in m["files"]}, set(GOOD)); self.assertEqual(next(f for f in m["files"] if f["path"] == "main.py")["purpose"], "prog")
        self.assertEqual(len(m["files"][0]["sha256"]), 64)
        out = run_project_tests(self.store, "calc"); self.assertTrue(out["ok"], out); self.assertEqual(self.store.manifest("calc")["status"], "passing")
        self.assertEqual(self.store.history("calc")[0]["kind"], "test"); self.assertEqual(self.store.read_file("calc", "main.py")[0], GOOD["main.py"])
        self.assertEqual(self.store.unique_name("calc"), "calc-2"); self.assertTrue((self.store.project_dir("calc") / "main.py").is_file()); self.assertFalse((self.store.project_dir("calc") / "manifest.json").exists())
        self.store.delete("calc"); self.assertFalse(self.store.exists("calc")); self.assertEqual(self.store.list(), [])
    def test_names_and_reads_are_sandboxed(self):
        for bad in ["../x", "A", "a", "a/b", ".."]:
            with self.assertRaises(SecurityError): self.store.project_dir(bad)
        self.store.create("site", description="d", kind="web", request="r", model="m", files=[])
        for bad in ["../x", "/etc/passwd", "C:\\Windows\\win.ini"]:
            with self.assertRaises(SecurityError): self.store.read_file("site", bad)
        with self.assertRaises(FileNotFoundError): self.store.read_file("site", "nope.txt")
    def test_user_edits_are_noticed(self):
        self.store.create("site", description="d", kind="web", request="r", model="m", files=[{"path": "index.html", "purpose": "p"}]); self.store.write_file("site", "index.html", "<h1>a</h1>")
        h1 = self.store.refresh_files("site")["files"][0]["sha256"]; self.store.write_file("site", "index.html", "<h1>b</h1>", overwrite=True); self.assertNotEqual(self.store.refresh_files("site")["files"][0]["sha256"], h1)

if __name__ == "__main__": unittest.main()
