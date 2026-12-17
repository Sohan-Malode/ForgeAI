"""Child-process guard for approved workspace Python execution.

Audit hooks restrict Python-level filesystem and process APIs. This is not OS-level isolation.
"""
import json, os, runpy, sys, sysconfig

BLOCKED_PREFIXES = ('socket.', 'subprocess.', 'ctypes.', 'multiprocessing.', 'winreg.', '_winapi.', 'pty.')
BLOCKED_EXACT = frozenset({'os.system','os.exec','os.spawn','os.fork','os.startfile','os.kill','os.remove','os.rename',
                 'os.replace','os.rmdir','os.mkdir','os.truncate','os.chmod','os.chown','os.symlink','os.link',
                 'os.putenv','os.unsetenv','webbrowser.open'})
BLOCKED_IMPORTS = frozenset({'socket','subprocess','ctypes','multiprocessing','pty','webbrowser','winreg','requests','httpx','urllib3','inspect',
                             'gc','traceback'})
READ_PATH_EVENTS = frozenset({'os.listdir','os.scandir'})
WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_APPEND | os.O_CREAT | os.O_TRUNC


def main():
    req = json.loads(sys.stdin.buffer.read().decode('ascii'))
    blocked_prefixes = BLOCKED_PREFIXES
    blocked_exact = BLOCKED_EXACT
    blocked_imports = BLOCKED_IMPORTS
    read_path_events = READ_PATH_EVENTS
    write_flags = WRITE_FLAGS
    workspace = os.path.normcase(os.path.realpath(req['workspace']))
    scratch = os.path.normcase(os.path.realpath(req['scratch']))
    target = os.path.realpath(req['target'])
    roots = (workspace, scratch)
    paths = sysconfig.get_paths()
    read_roots = roots + tuple(os.path.normcase(os.path.realpath(paths[k])) for k in ('stdlib', 'platstdlib') if paths.get(k)) + (
        os.path.normcase(os.path.realpath(os.path.join(sys.base_prefix, 'DLLs'))),
    )
    package_roots = tuple(os.path.normcase(os.path.realpath(paths[k])) for k in ('purelib', 'platlib') if paths.get(k))

    def inside(path, allowed_roots):
        try:
            resolved = os.path.normcase(os.path.realpath(path))
            if not any(resolved == root or resolved.startswith(root + os.sep) for root in roots) and any(
                    resolved == root or resolved.startswith(root + os.sep) for root in package_roots):
                return False
            return any(os.path.commonpath([resolved, root]) == root for root in allowed_roots)
        except (ValueError, TypeError, OSError):
            return False

    def audit(event, args):
        if event in blocked_exact or event.startswith(blocked_prefixes):
            raise PermissionError('Blocked by ForgeAI execution restrictions: ' + event)
        if event == 'import' and str(args[0]).split('.')[0] in blocked_imports:
            raise PermissionError('Blocked import by ForgeAI execution restrictions: ' + str(args[0]))
        if event == 'open':
            path = args[0] if args else None
            mode = args[1] if len(args) > 1 else None
            flags = args[2] if len(args) > 2 else None
            writing = (isinstance(mode, str) and any(c in mode for c in 'wax+')) or (isinstance(flags, int) and flags & write_flags)
            if isinstance(path, (str, bytes, os.PathLike)):
                if writing and not inside(path, (scratch,)):
                    raise PermissionError('Writes are allowed only in the temporary execution directory')
                if not writing and not inside(path, read_roots):
                    raise PermissionError('Reads are allowed only in the workspace and Python library folders')
        elif event in read_path_events and args and not inside(args[0], read_roots):
            raise PermissionError('Directory access is allowed only in the workspace and Python library folders')

    def denied_frame(*_args, **_kwargs):
        raise PermissionError('Blocked frame inspection by ForgeAI execution restrictions')

    sys._getframe = denied_frame
    if hasattr(sys, '_current_frames'):
        sys._current_frames = denied_frame
    sys.addaudithook(audit)
    sys.argv = [target, *req.get('argv', [])]
    os.chdir(workspace)
    try:
        runpy.run_path(target, run_name='__main__')
    except SystemExit as exc:
        code = exc.code
        if code is None:
            raise SystemExit(0)
        if isinstance(code, int):
            raise SystemExit(code)
        print(code, file=sys.stderr)
        raise SystemExit(1)


main()
