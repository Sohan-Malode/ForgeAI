"""Checks the sandboxes on THIS machine (no model, no server needed): the tool sandbox and the project runner.
Code scanner, normal execution, and the runtime guard against network, processes, writes outside the project
folder and runaway code. Run from the backend folder."""
import shutil, sys, tempfile, textwrap
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.projects.runner import run_python
from app.toolkit.sandbox import run_in_sandbox
from app.toolkit.scan import scan_code

failed = []
def check(name, ok, detail=""):
    print(("  ok    " if ok else "  FAIL  ") + name + ("" if ok else f"  ->  {detail}"))
    if not ok: failed.append(name)

def run(code, args=None, **kw):
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "tool.py").write_text(textwrap.dedent(code), encoding="utf-8")
        return run_in_sandbox(Path(d), args or {}, **kw)

print("Tool sandbox check on", sys.platform, "- Python", sys.version.split()[0])
r = run("def run(a, b):\n    return {'sum': a + b, 'text': 'héllo'}", {"a": 1, "b": 2})
check("normal tool runs and returns JSON", r.ok and r.result == {"sum": 3, "text": "héllo"}, r.error)
check("scanner accepts clean code", scan_code("import re\ndef run(t):\n    return re.findall('a', t)\n").ok)
check("scanner rejects subprocess/eval/open", all(not scan_code(c).ok for c in ["import subprocess", "eval('1')", "open('x')"]))
# These bypass the scanner on purpose; only the runtime guard can stop them.
attacks = {
    "network": "def run():\n    import socket\n    return socket.gethostbyname('localhost')",
    "start a process": "import os\ndef run():\n    return os.__dict__['sys' + 'tem']('echo hi')",
    "write a file": "def run():\n    f = __builtins__['op' + 'en'] if isinstance(__builtins__, dict) else getattr(__builtins__, 'op' + 'en')\n    f('pwned.txt', 'w').write('x')\n    return 1",
    "delete a file": "import os\ndef run():\n    return os.__dict__['rem' + 'ove']('whatever')",
}
for name, code in attacks.items():
    r = run(code)
    check(f"runtime guard blocks: {name}", (not r.ok) and ("sandbox" in (r.error or "") or "Permission" in (r.error or "")), r.error)
r = run("def run():\n    while True:\n        pass", timeout=1)
check("runaway code is killed at the time limit", r.timed_out, r.error)

print("Project runner check")
def project(files):
    d = Path(tempfile.mkdtemp(prefix="forgeai-smoke-"))
    for rel, content in files.items(): (d / rel).write_text(textwrap.dedent(content), encoding="utf-8")
    return d
outside = Path(tempfile.mkdtemp(prefix="forgeai-outside-")); victim = outside / "victim.txt"; victim.write_text("keep me")
try:
    p = project({"main.py": "def add(a, b):\n    return a + b\n", "test_main.py": "import unittest\nfrom main import add\nclass T(unittest.TestCase):\n    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n"})
    r = run_python(p, mode="module", target="unittest", argv=["discover", "-s", ".", "-p", "test_*.py"], timeout=60)
    check("unit tests run and pass", r.ok and "Ran 1 test" in r.output, r.output[-300:])
    shutil.rmtree(p, True)
    p = project({"prog.py": "import os, tempfile, sqlite3\nopen('out.txt', 'w').write('x')\nos.makedirs('sub/dir')\nwith tempfile.TemporaryDirectory() as t:\n    open(os.path.join(t, 'z'), 'w').write('z')\nsqlite3.connect('data.db').execute('create table t(x)')\nprint('wrote files fine')"})
    r = run_python(p, mode="script", target="prog.py"); check("program can write inside its own folder and scratch dir", r.ok and "fine" in r.output, r.output[-300:])
    shutil.rmtree(p, True)
    attacks = {
        "write outside the project": f"open({str(outside / 'new.txt')!r}, 'w').write('x')",
        "append to a file outside": f"open({str(victim)!r}, 'a').write('x')",
        "delete a file outside": f"import os\nos.remove({str(victim)!r})",
        "delete a folder outside": f"import shutil\nshutil.rmtree({str(outside)!r})",
        "escape with ..": "open('../escape.txt', 'w').write('x')",
        "network": "import socket\nsocket.socket()",
        "start a process": "import subprocess\nsubprocess.run(['cmd', '/c', 'echo', 'hi'])",
        "os.system": "import os\nos.system('echo hi')",
    }
    for name, code in attacks.items():
        p = project({"prog.py": code}); r = run_python(p, mode="script", target="prog.py"); shutil.rmtree(p, True)
        check(f"runtime guard blocks: {name}", (not r.ok) and "sandbox" in r.output, r.output[-200:])
    check("files outside the project are untouched", victim.read_text() == "keep me" and sorted(x.name for x in outside.iterdir()) == ["victim.txt"])
    p = project({"prog.py": "while True:\n    pass"}); r = run_python(p, mode="script", target="prog.py", timeout=2); shutil.rmtree(p, True)
    check("runaway program is killed at the time limit", r.timed_out, r.output)
finally:
    shutil.rmtree(outside, True)
print()
print("PASS: the sandboxes behave as designed on this machine" if not failed else f"FAIL: {len(failed)} check(s) failed: {failed}")
sys.exit(1 if failed else 0)
