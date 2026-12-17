import sys, tempfile, textwrap, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.toolkit.sandbox import run_in_sandbox
from app.toolkit.scan import scan_code

def tool(code):
    d = tempfile.TemporaryDirectory(); (Path(d.name) / "tool.py").write_text(textwrap.dedent(code), encoding="utf-8"); return d

def run(code, args=None, **kw):
    d = tool(code)
    try: return run_in_sandbox(Path(d.name), args or {}, **kw)
    finally: d.cleanup()

class ScanTests(unittest.TestCase):
    def blocked(self, code): return [f.message for f in scan_code(textwrap.dedent(code)).blocked]
    def test_clean_code_passes(self):
        r = scan_code("import re, json, math\nfrom collections import Counter\nimport os.path\ndef run(text):\n    return len(re.findall(r'\\w+', text))\n")
        self.assertTrue(r.ok); self.assertEqual(r.third_party, [])
    def test_blocks_dangerous_things(self):
        cases = ["import subprocess", "import socket", "from os import system", "import os\nos.system('x')", "import os as o\no.remove('x')",
                 "eval('1')", "exec('x')", "open('f')", "__import__('os')", "x = ().__class__.__bases__", "import urllib.request",
                 "from . import x", "import sys\nsys.modules", "import shutil", "getattr(1,'a')", "import ctypes", "def f(: pass"]
        for c in cases: self.assertTrue(self.blocked(c), c)
    def test_blocks_indirect_file_read_and_frame_access(self):
        for code in ["import io\nio.open('secret.txt').read()", "from io import open as file_open\nfile_open('secret.txt').read()",
                     "import inspect\ninspect.currentframe()", "import sys\nsys._getframe()", "import sys\nsys._current_frames()"]:
            self.assertTrue(self.blocked(code), code)
    def test_allows_safe_lookalikes(self):
        for c in ["import os\nx = os.path.join('a','b')", "import urllib.parse\nurllib.parse.quote('a b')", "import sys\nprint(sys.version)",
                  "class A:\n    def __init__(self):\n        super().__init__()\n    def __repr__(self):\n        return type(self).__name__"]:
            self.assertEqual(self.blocked(c), [], c)
    def test_third_party_is_reported_as_dependency(self):
        r = scan_code("import numpy\nimport re\n"); self.assertEqual(r.third_party, ["numpy"]); self.assertTrue(r.ok)
        self.assertTrue(any("third-party" in f.message for f in r.findings))

class SandboxTests(unittest.TestCase):
    def test_runs_a_normal_tool(self):
        r = run("def run(a, b=2):\n    return {'sum': a + b, 'text': 'héllo ✓'}", {"a": 40})
        self.assertTrue(r.ok, r.error); self.assertEqual(r.result, {"sum": 42, "text": "héllo ✓"})
    def test_reports_tool_exceptions_without_crashing(self):
        r = run("def run(x):\n    return 1 / x", {"x": 0}); self.assertFalse(r.ok); self.assertIn("ZeroDivisionError", r.error)
        r = run("def run():\n    return {1, 2}"); self.assertFalse(r.ok); self.assertIn("TypeError", r.error)  # not JSON
        r = run("def run(x):\n    return x", {"nope": 1}); self.assertFalse(r.ok)
    def test_captures_prints_and_keeps_stdout_clean(self):
        r = run("def run():\n    print('debug line')\n    return 7"); self.assertTrue(r.ok); self.assertEqual(r.result, 7); self.assertIn("debug line", r.log)
    def test_timeout_kills_runaway_code(self):
        r = run("def run():\n    while True:\n        pass", timeout=1); self.assertFalse(r.ok); self.assertTrue(r.timed_out); self.assertLess(r.duration_ms, 5000)
    def test_output_spam_is_cut_off(self):
        r = run("import sys\ndef run():\n    import os\n    while True:\n        os.write(1, b'x' * 100000)", timeout=10)
        self.assertFalse(r.ok); self.assertLess(r.duration_ms, 9000)
    def test_runtime_guard_blocks_even_when_the_static_scan_is_bypassed(self):
        # These all evade the AST scan (built by string tricks / indirect access) and must be stopped at runtime.
        attacks = {
            "network": "def run():\n    m = 'soc' + 'ket'\n    s = __builtins__['__imp' + 'ort__'](m) if isinstance(__builtins__, dict) else getattr(__builtins__, '__imp' + 'ort__')(m)\n    return s.gethostbyname('localhost')",
            "process": "import os\ndef run():\n    return os.__dict__['sys' + 'tem']('echo hi')",
            "write file": "def run():\n    f = __builtins__['op' + 'en'] if isinstance(__builtins__, dict) else getattr(__builtins__, 'op' + 'en')\n    f('pwned.txt', 'w').write('x')\n    return 1",
            "delete": "import os\ndef run():\n    return os.__dict__['rem' + 'ove']('whatever')",
            "exec": "def run():\n    f = __builtins__['ex' + 'ec'] if isinstance(__builtins__, dict) else getattr(__builtins__, 'ex' + 'ec')\n    f('x = 1')\n    return 1",
        }
        for name, code in attacks.items():
            r = run(code)
            self.assertFalse(r.ok, name)
            self.assertTrue("sandbox" in (r.error or "") or "PermissionError" in (r.error or ""), f"{name}: {r.error}")
    def test_runtime_blocks_file_reads_outside_tool_and_python_roots(self):
        with tempfile.TemporaryDirectory() as outside:
            secret = Path(outside) / "secret.txt"
            secret.write_text("private", encoding="utf-8")
            for code in [f"import io\ndef run():\n    return io.open({str(secret)!r}, encoding='utf-8').read()",
                         f"import os\ndef run():\n    return os.listdir({str(Path(outside))!r})"]:
                r = run(code)
                self.assertFalse(r.ok, r)
                self.assertIn("sandbox", r.error or "")
    def test_runtime_blocks_frame_inspection_independently_of_scanner(self):
        for code in ["import inspect\ndef run(): return inspect.currentframe()",
                     "import sys\ndef run(): return sys._getframe()",
                     "import sys\ndef run(): return sys._current_frames()"]:
            r = run(code)
            self.assertFalse(r.ok, r)
            self.assertIn("sandbox", r.error or "")
    def test_runtime_policy_does_not_follow_mutated_module_globals(self):
        code = "import sys\nsys.modules['__main__'].DENY_IMPORT = frozenset()\nimport socket\ndef run(): return 1"
        r = run(code)
        self.assertFalse(r.ok, r)
        self.assertIn("import socket", r.error or "")
    def test_scratch_dir_is_empty_and_removed(self):
        r = run("import os\ndef run():\n    return sorted(os.listdir('.')) if hasattr(os, 'listdir') else None"); self.assertTrue(r.ok, r.error); self.assertEqual(r.result, [])
    def test_secrets_in_environment_are_not_visible(self):
        import os; os.environ["FORGEAI_TEST_SECRET"] = "s3cret"
        try:
            r = run("import os\ndef run():\n    return os.environ.get('FORGEAI_TEST_SECRET')"); self.assertTrue(r.ok, r.error); self.assertIsNone(r.result)
        finally: del os.environ["FORGEAI_TEST_SECRET"]

if __name__ == "__main__": unittest.main()
