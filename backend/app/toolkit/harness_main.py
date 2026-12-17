"""Runs ONE tool call inside its own Python process (python -I harness_main.py, JSON on stdin).

Defence in depth for generated code: a CPython audit hook (cannot be removed from Python code) refuses network,
process, file-write/delete, ctypes and (while run() executes) exec/compile events. This is not an OS sandbox.
Everything is ASCII-JSON over stdin/stdout so Windows code pages cannot corrupt data.
"""
import importlib.util
import io
import json
import os
import sys
import sysconfig

MARK = "@@FORGE_RESULT@@"
MAX_RESULT_CHARS = 200_000
LOG_CHARS = 4000

DENY_PREFIX = ("socket.", "shutil.", "ctypes.", "subprocess.", "multiprocessing.", "winreg.", "_winapi.", "pty.")
DENY_EXACT = frozenset({"os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "os.forkpty", "os.startfile", "os.kill",
              "os.killpg", "os.remove", "os.rename", "os.replace", "os.rmdir", "os.mkdir", "os.truncate", "os.chmod",
              "os.chown", "os.symlink", "os.link", "os.mkfifo", "os.mknod", "os.putenv", "os.unsetenv",
              "webbrowser.open", "code.interact"})
DENY_IMPORT = frozenset({"socket", "subprocess", "ctypes", "multiprocessing", "shutil", "pty", "webbrowser", "winreg",
               "gc", "traceback"})
WRITE_FLAGS = (os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC)


class Capture(io.TextIOBase):
    def __init__(self):
        self.parts, self.size = [], 0

    def write(self, s):
        if self.size < LOG_CHARS:
            self.parts.append(s[: LOG_CHARS - self.size])
            self.size += len(s)
        return len(s)

    def text(self):
        return "".join(self.parts)


def main():
    req = json.loads(sys.stdin.buffer.read().decode("ascii"))
    deny_prefix = DENY_PREFIX
    deny_exact = DENY_EXACT
    deny_import = DENY_IMPORT
    write_flags = WRITE_FLAGS
    tool_dir, args, deps = req["tool_dir"], req["args"], req.get("deps_dir")
    roots = [os.path.normcase(os.path.realpath(tool_dir)), os.path.normcase(os.path.realpath(os.getcwd()))]
    if deps:
        roots.append(os.path.normcase(os.path.realpath(deps)))
    paths = sysconfig.get_paths()
    roots.extend(os.path.normcase(os.path.realpath(paths[k])) for k in ("stdlib", "platstdlib") if paths.get(k))
    roots.append(os.path.normcase(os.path.realpath(os.path.join(sys.base_prefix, "DLLs"))))
    allowed_reads = tuple(dict.fromkeys(roots))
    package_roots = tuple(os.path.normcase(os.path.realpath(paths[k])) for k in ("purelib", "platlib") if paths.get(k))

    def inside(path):
        if not isinstance(path, (str, bytes, os.PathLike)):
            return False
        try:
            resolved = os.path.normcase(os.path.realpath(os.fspath(path)))
            is_tool_or_candidate = any(resolved == root or resolved.startswith(root + os.sep)
                                       for root in allowed_reads[:2 + bool(deps)])
            if not is_tool_or_candidate and any(resolved == root or resolved.startswith(root + os.sep) for root in package_roots):
                return False
            return any(resolved == root or resolved.startswith(root + os.sep) for root in allowed_reads)
        except (OSError, TypeError, ValueError):
            return False

    strict = False

    def hook(event, audit_args):
        nonlocal strict
        if event in deny_exact or event.startswith(deny_prefix):
            raise PermissionError(f"blocked by the ForgeAI sandbox: {event}")
        if event == "open":
            path = audit_args[0] if audit_args else None
            mode = audit_args[1] if len(audit_args) > 1 else None
            flags = audit_args[2] if len(audit_args) > 2 else None
            writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (isinstance(flags, int) and flags & write_flags)
            if writing:
                raise PermissionError("blocked by the ForgeAI sandbox: writing files")
            if isinstance(path, (str, bytes, os.PathLike)) and not inside(path):
                raise PermissionError("blocked by the ForgeAI sandbox: reading files outside tool and Python library directories")
        elif event in ("os.listdir", "os.scandir") and audit_args and not inside(audit_args[0]):
            raise PermissionError("blocked by the ForgeAI sandbox: listing files outside tool and Python library directories")
        elif event == "import" and str(audit_args[0]).split(".")[0] in deny_import:
            raise PermissionError(f"blocked by the ForgeAI sandbox: import {audit_args[0]}")
        elif strict and event in ("exec", "compile"):
            raise PermissionError("blocked by the ForgeAI sandbox: dynamic code")

    def denied_frame(*_args, **_kwargs):
        raise PermissionError("blocked by the ForgeAI sandbox: frame inspection")

    # Remove the direct frame API before generated code receives the sys module.
    sys._getframe = denied_frame
    if hasattr(sys, "_current_frames"):
        sys._current_frames = denied_frame
    if deps:
        sys.path.insert(0, deps)
    cap = Capture()
    real_out = sys.__stdout__
    sys.stdout = sys.stderr = cap
    sys.addaudithook(hook)
    payload = {}
    try:
        spec = importlib.util.spec_from_file_location("forge_tool", os.path.join(tool_dir, "tool.py"))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        strict = True
        value = mod.run(**args)
        strict = False
        text = json.dumps(value)
        if len(text) > MAX_RESULT_CHARS:
            raise ValueError("result is too large")
        payload = {"ok": True, "result": json.loads(text)}
    except BaseException as e:  # noqa: BLE001 - everything the tool does wrong is reported, never raised
        strict = False
        payload = {"ok": False, "error": f"{type(e).__name__}: {e}"[:500]}
    payload["log"] = cap.text()
    real_out.write(MARK + json.dumps(payload) + "\n")
    real_out.flush()


main()
