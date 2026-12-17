"""Runs generated project code (tests or the program) in its own process: python -I -X utf8 harness_project.py.

A CPython audit hook refuses common network/process APIs, confines writes to the project and scratch folders, and
limits reads to those folders plus Python library paths needed for imports. This is not OS-level isolation.
JSON request on stdin (ASCII); the program's own stdin is replaced by req["stdin"].
"""
import io
import json
import os
import runpy
import sys
import sysconfig
import traceback

DENY_PREFIX = ("socket.", "subprocess.", "multiprocessing.", "ctypes.", "winreg.", "_winapi.", "pty.")
DENY_EXACT = frozenset({"os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "os.forkpty", "os.startfile", "os.kill",
              "os.killpg", "os.putenv", "os.unsetenv", "webbrowser.open", "code.interact"})
DENY_IMPORT = frozenset({"socket", "subprocess", "ctypes", "multiprocessing", "pty", "webbrowser", "winreg", "gc", "traceback"})
PATH_EVENTS = frozenset({"os.remove", "os.rename", "os.replace", "os.rmdir", "os.mkdir", "os.truncate", "os.chmod", "os.chown",
               "os.symlink", "os.link", "os.mkfifo", "os.mknod", "os.utime", "shutil.rmtree", "shutil.copyfile",
               "shutil.copymode", "shutil.copystat", "shutil.copytree", "shutil.move", "shutil.chown",
               "shutil.make_archive", "shutil.unpack_archive", "tempfile.mkstemp", "tempfile.mkdtemp", "sqlite3.connect"})
READ_PATH_EVENTS = frozenset({"os.listdir", "os.scandir"})
WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC


def main():
    req = json.loads(sys.stdin.buffer.read().decode("ascii"))
    deny_prefix = DENY_PREFIX
    deny_exact = DENY_EXACT
    deny_import = DENY_IMPORT
    path_events = PATH_EVENTS
    read_path_events = READ_PATH_EVENTS
    write_flags = WRITE_FLAGS
    project = os.path.realpath(req["project_dir"])
    allowed = tuple(os.path.normcase(os.path.realpath(p)) for p in [project, *req.get("extra_allowed", [])])
    paths = sysconfig.get_paths()
    read_roots = allowed + tuple(os.path.normcase(os.path.realpath(paths[k])) for k in ("stdlib", "platstdlib") if paths.get(k)) + (
        os.path.normcase(os.path.realpath(os.path.join(sys.base_prefix, "DLLs"))),)
    package_roots = tuple(os.path.normcase(os.path.realpath(paths[k])) for k in ("purelib", "platlib") if paths.get(k))
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    sys.stdin = io.TextIOWrapper(io.BytesIO(req.get("stdin", "").encode("utf-8")), encoding="utf-8")
    sys.dont_write_bytecode = True
    os.chdir(project)
    sys.path.insert(0, project)

    def inside(p):
        try:
            rp = os.path.normcase(os.path.realpath(os.fspath(p)))
        except Exception:
            return False
        return any(rp == a or rp.startswith(a + os.sep) for a in allowed)

    def readable(p):
        try:
            rp = os.path.normcase(os.path.realpath(os.fspath(p)))
        except Exception:
            return False
        if not any(rp == a or rp.startswith(a + os.sep) for a in allowed) and any(
                rp == a or rp.startswith(a + os.sep) for a in package_roots):
            return False
        return any(rp == a or rp.startswith(a + os.sep) for a in read_roots)

    def pathlike(x):
        return isinstance(x, (str, bytes, os.PathLike))

    def deny(what):
        raise PermissionError(f"blocked by the ForgeAI sandbox: {what}")

    def denied_frame(*_args, **_kwargs):
        deny("frame inspection")

    sys._getframe = denied_frame
    if hasattr(sys, "_current_frames"):
        sys._current_frames = denied_frame

    def hook(event, args):
        if event in deny_exact or event.startswith(deny_prefix):
            deny(event)
        if event == "open":
            path = args[0]
            mode = args[1] if len(args) > 1 else None
            flags = args[2] if len(args) > 2 else None
            writing = (isinstance(mode, str) and any(c in mode for c in "wax+")) or (isinstance(flags, int) and flags & write_flags)
            if pathlike(path):
                if writing and not inside(path):
                    deny("writing outside the project folder")
                if not writing and not readable(path):
                    deny("reading outside the project and Python library folders")
        elif event in path_events:
            for a in args:
                if pathlike(a) and a != ":memory:" and not inside(a):
                    deny(f"{event} outside the project folder")
        elif event in read_path_events and args and not readable(args[0]):
            deny(f"{event} outside the project and Python library folders")
        elif event == "import" and str(args[0]).split(".")[0] in deny_import:
            deny(f"import {args[0]}")

    sys.addaudithook(hook)
    target, argv = req["target"], req.get("argv", [])
    code = 0
    try:
        if req["mode"] == "module":
            sys.argv = [target, *argv]
            runpy.run_module(target, run_name="__main__", alter_sys=True)
        else:
            sys.argv = [target, *argv]
            runpy.run_path(os.path.join(project, target), run_name="__main__")
    except SystemExit as e:
        if e.code is None:
            code = 0
        elif isinstance(e.code, int):
            code = e.code
        else:
            print(e.code, file=sys.stderr)
            code = 1
    except BaseException:  # noqa: BLE001
        traceback.print_exc()
        code = 1
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)


main()
