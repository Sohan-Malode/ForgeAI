"""Static safety scan of generated tool code (stdlib only).

Generated tools must be pure functions of their arguments: no files, network, processes or dynamic code.
This scan is a first filter; the runtime guard in harness_main.py is the second layer. Neither is an
OS-level sandbox, which is why every tool also needs your approval before it can run.
"""
from __future__ import annotations
import ast
import sys
from dataclasses import dataclass, field

BLOCKED_MODULES = {
    "subprocess", "socket", "ssl", "ctypes", "multiprocessing", "importlib", "pickle", "marshal", "shelve", "pty",
    "signal", "resource", "webbrowser", "http", "urllib", "ftplib", "smtplib", "telnetlib", "xmlrpc", "asyncio",
    "requests", "httpx", "aiohttp", "builtins", "gc", "inspect", "code", "codeop", "runpy", "pkgutil", "zipimport",
    "shutil", "tempfile", "glob", "pathlib", "fileinput", "dbm", "sqlite3", "mmap", "platform", "getpass", "pwd",
    "grp", "winreg", "msvcrt", "_winapi", "posix", "nt", "sysconfig", "site", "pdb", "trace", "tracemalloc",
}
ALLOWED_SUBMODULES = {"urllib.parse"}                 # pure string handling, no I/O
RESTRICTED = {                                         # module -> attributes that are fine to use
    "os": {"path", "sep", "linesep", "name", "pathsep", "curdir", "pardir", "extsep"},
    "sys": {"version", "version_info", "maxsize", "platform", "float_info", "byteorder"},
}
BLOCKED_CALLS = {"eval", "exec", "compile", "__import__", "open", "input", "breakpoint", "exit", "quit",
                 "globals", "locals", "vars", "getattr", "setattr", "delattr", "memoryview"}
BLOCKED_DUNDERS = {"__class__", "__bases__", "__subclasses__", "__mro__", "__globals__", "__builtins__", "__code__",
                   "__dict__", "__closure__", "__func__", "__self__", "__module__", "__import__", "__loader__",
                   "__spec__", "__getattribute__", "__reduce__", "__reduce_ex__", "__getstate__", "__setstate__"}
BLOCKED_NAMES = {"__builtins__", "__import__", "__loader__", "__spec__"}

# --- "project" mode: whole programs may use files (confined to their folder at runtime) but never the network,
# --- processes, dynamic code or third-party packages.
PROJECT_ALLOWED_MODULES = {"pathlib", "shutil", "tempfile", "glob", "fileinput", "platform", "sqlite3"}
PROJECT_BLOCKED_CALLS = {"eval", "exec", "compile", "__import__", "breakpoint"}
PROJECT_BLOCKED_DUNDERS = {"__subclasses__", "__globals__", "__builtins__", "__code__", "__closure__", "__import__",
                           "__loader__", "__spec__", "__getattribute__", "f_back", "f_globals", "f_locals",
                           "f_trace", "gi_frame", "cr_frame", "tb_frame"}
BLOCKED_FILE_ATTRIBUTES = {"open", "read_text", "read_bytes", "write_text", "write_bytes", "read", "readinto"}
FRAME_MODULES = {"inspect", "gc", "ctypes"}
PROJECT_DENY_ATTRS = {
    "os": {"system", "popen", "execv", "execve", "execl", "execle", "execlp", "execlpe", "execvp", "execvpe", "spawnl",
           "spawnle", "spawnlp", "spawnlpe", "spawnv", "spawnve", "spawnvp", "spawnvpe", "posix_spawn", "posix_spawnp",
           "fork", "forkpty", "kill", "killpg", "startfile", "putenv", "unsetenv", "chroot"},
    "sys": {"modules", "settrace", "setprofile", "addaudithook", "_getframe", "_current_frames"},
}

@dataclass(frozen=True)
class Finding:
    severity: str      # "block" | "warn"
    message: str
    line: int = 0

    def public(self) -> dict:
        return {"severity": self.severity, "message": self.message, "line": self.line}


@dataclass
class ScanResult:
    findings: list[Finding] = field(default_factory=list)
    third_party: list[str] = field(default_factory=list)

    @property
    def blocked(self) -> list[Finding]:
        return [f for f in self.findings if f.severity == "block"]

    @property
    def ok(self) -> bool:
        return not self.blocked


def scan_code(code: str, mode: str = "tool", local_modules: frozenset[str] = frozenset()) -> ScanResult:
    project = mode == "project"
    blocked_modules = BLOCKED_MODULES - PROJECT_ALLOWED_MODULES if project else BLOCKED_MODULES
    blocked_calls = PROJECT_BLOCKED_CALLS if project else BLOCKED_CALLS
    blocked_dunders = PROJECT_BLOCKED_DUNDERS if project else BLOCKED_DUNDERS
    res = ScanResult()
    try:
        tree = ast.parse(code)
    except SyntaxError as e:
        res.findings.append(Finding("block", f"Syntax error: {e.msg}", e.lineno or 0))
        return res

    aliases: dict[str, str] = {}   # local name -> "os" / "sys"
    third: set[str] = set()

    def block(msg: str, node: ast.AST) -> None:
        res.findings.append(Finding("block", msg, getattr(node, "lineno", 0)))

    def check_module(name: str, node: ast.AST) -> None:
        top = name.split(".")[0]
        if name in ALLOWED_SUBMODULES or any(name.startswith(a + ".") for a in ALLOWED_SUBMODULES):
            return
        if top in blocked_modules:
            block(f"Importing '{name}' is not allowed (generated code cannot use the network or start processes)" if project
                  else f"Importing '{name}' is not allowed (generated tools cannot use files, network or processes)", node)
        elif top not in RESTRICTED and top not in sys.stdlib_module_names and top not in local_modules:
            third.add(top)

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                check_module(a.name, node)
                if a.name.split(".")[0] in RESTRICTED:
                    aliases[a.asname or a.name.split(".")[0]] = a.name.split(".")[0]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                block("Relative imports are not allowed; a tool is a single file", node)
                continue
            mod = node.module or ""
            check_module(mod, node)
            if not project and mod == "io" and any(a.name == "open" for a in node.names):
                block("Importing 'io.open' is not allowed in generated tools", node)
            if not project and mod == "io" and any(a.name == "open" for a in node.names):
                block("Importing 'io.open' is not allowed in generated tools", node)
            if mod.split(".")[0] in RESTRICTED:
                top_mod = mod.split(".")[0]
                for a in node.names:
                    if (a.name in PROJECT_DENY_ATTRS[top_mod]) if project else (a.name not in RESTRICTED[top_mod]):
                        block(f"'{mod}.{a.name}' is not allowed", node)
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in blocked_calls:
            block(f"Calling '{node.func.id}()' is not allowed", node)
        elif isinstance(node, ast.Attribute):
            if not project and node.attr in BLOCKED_FILE_ATTRIBUTES:
                block(f"Filesystem access through '.{node.attr}' is not allowed in generated tools", node)
            if node.attr in blocked_dunders:
                block(f"Accessing '{node.attr}' is not allowed", node)
            if project and node.attr in PROJECT_BLOCKED_DUNDERS:
                block(f"Accessing '{node.attr}' is not allowed", node)
            if isinstance(node.value, ast.Name) and node.value.id in aliases:
                mod = aliases[node.value.id]
                if (node.attr in PROJECT_DENY_ATTRS[mod]) if project else (node.attr not in RESTRICTED[mod]):
                    block(f"'{mod}.{node.attr}' is not allowed", node)
        elif isinstance(node, ast.Name) and node.id in BLOCKED_NAMES:
            block(f"Using '{node.id}' is not allowed", node)
        elif isinstance(node, ast.Name) and project and node.id in FRAME_MODULES:
            block(f"Using '{node.id}' is not allowed in generated projects", node)
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            res.findings.append(Finding("warn", "Uses global state; tools should be pure functions", node.lineno))
        elif isinstance(node, ast.While) and isinstance(node.test, ast.Constant) and node.test.value is True \
                and not any(isinstance(n, (ast.Break, ast.Return)) for n in ast.walk(node)):
            res.findings.append(Finding("warn", "'while True' loop without a break or return; it may run until the time limit", node.lineno))

    res.third_party = sorted(third)
    for t in res.third_party:
        if project:
            res.findings.append(Finding("block", f"Uses the third-party package '{t}'; generated projects may only use the Python standard library", 0))
        else:
            res.findings.append(Finding("warn", f"Uses the third-party package '{t}'; installing it needs your approval", 0))
    return res
