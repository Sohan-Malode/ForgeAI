#!/usr/bin/env python3
"""ForgeAI installer and launcher.  Standard library only, so it runs before anything is installed.

    python scripts/forgeai_setup.py install   [--model NAME] [--yes] [--no-launch] [--no-browser] [--skip-ollama]
    python scripts/forgeai_setup.py launch    [--no-browser]

"Install ForgeAI.bat" and "Start ForgeAI.bat" are thin wrappers around this file. The install has five steps:

    1. Download ForgeAI        verify the downloaded package is complete
    2. Install ForgeAI         Python environment, dependencies, the web UI
    3. Configure Ollama        install it if needed, start it, download the selected model
    4. Initialize ForgeAI      storage, database and workspace folders (and a self-check)
    5. Launch ForgeAI          start the backend, verify health, open the browser

Problems with Ollama or the model are warnings, not failures: ForgeAI still installs and its home screen explains
what is missing. Everything printed is plain ASCII so it renders correctly in any Windows console.
"""
from __future__ import annotations

import sys

if sys.version_info < (3, 10):
    print("ForgeAI needs Python 3.10 or newer; this is Python %d.%d." % sys.version_info[:2])
    sys.exit(1)

import argparse
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import time
import traceback
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
BACKEND = ROOT / "backend"
FRONTEND = ROOT / "frontend"
DIST = FRONTEND / "dist"
VENV = BACKEND / ".venv"
IS_WIN = os.name == "nt"
VENV_PY = VENV / ("Scripts/python.exe" if IS_WIN else "bin/python")
DATA = Path(os.environ.get("FORGEAI_DATA", str(ROOT / "data")))
LOGS = DATA / "logs"
ENV_FILE = ROOT / "data" / "forgeai.env"        # choices made by the installer, e.g. the selected model

DEFAULT_MODEL = "qwen2.5-coder:3b"
DEFAULT_OLLAMA = "http://127.0.0.1:11434"
OLLAMA_SETUP_URL = "https://ollama.com/download/OllamaSetup.exe"
OLLAMA_PAGE = "https://ollama.com/download/windows"
TOTAL_STEPS = 5
MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-/]*(:[A-Za-z0-9._\-]+)?$")

WARNINGS: list[str] = []
DONE: list[str] = []


class Fail(Exception):
    """A problem that stops the install. `hint` tells the person what to do about it."""

    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.hint = hint


# ----------------------------------------------------------------------------------------------- console output
def say(text: str = "") -> None:
    print(text, flush=True)


def step(n: int, title: str) -> None:
    say()
    say("[%d/%d] %s" % (n, TOTAL_STEPS, title))
    say("-" * 60)


def ok(text: str) -> None:
    say("  [OK] " + text)


def info(text: str) -> None:
    say("  [..] " + text)


def warn(text: str) -> None:
    say("  [!]  " + text)
    WARNINGS.append(text)


def interactive() -> bool:
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except Exception:
        return False


def ask(prompt: str, default: str = "") -> str:
    try:
        reply = input(prompt).strip()
    except (EOFError, KeyboardInterrupt):
        say()
        return default
    return reply or default


# ----------------------------------------------------------------------------------------------- process helpers
def run(cmd, cwd=None, env=None, capture: bool = False, timeout=None) -> tuple[int, str]:
    """Run a command and return (exit code, output). Never raises: a missing program is exit code 127."""
    try:
        p = subprocess.run([str(c) for c in cmd], cwd=str(cwd) if cwd else None, env=env, text=True, errors="replace",
                           capture_output=capture, timeout=timeout)
        return p.returncode, ((p.stdout or "") + (p.stderr or "")) if capture else ""
    except subprocess.TimeoutExpired:
        return 124, "timed out"
    except OSError as e:
        return 127, str(e)


def refresh_path() -> None:
    """Pick up PATH entries added by installers that ran after this window opened (Python, Node, Ollama)."""
    if not IS_WIN:
        return
    try:
        import winreg
        keys = ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                (winreg.HKEY_CURRENT_USER, "Environment"))
        have = os.environ.get("PATH", "").split(os.pathsep)
        extra: list[str] = []
        for hive, sub in keys:
            try:
                with winreg.OpenKey(hive, sub) as k:
                    value, _ = winreg.QueryValueEx(k, "Path")
            except OSError:
                continue
            for part in os.path.expandvars(value).split(";"):
                if part and part not in have and part not in extra:
                    extra.append(part)
        os.environ["PATH"] = os.pathsep.join(have + extra)
    except Exception:
        pass


def winget_install(package_id: str, interactive_installer: bool = False) -> bool:
    winget = shutil.which("winget")
    if not IS_WIN or not winget:
        return False
    cmd = [winget, "install", "-e", "--id", package_id, "--accept-package-agreements", "--accept-source-agreements"]
    if not interactive_installer:
        cmd.append("--silent")
    code, _ = run(cmd)
    refresh_path()
    return code == 0


def download(url: str, dest: Path) -> bool:
    try:
        with urllib.request.urlopen(url, timeout=30) as r, open(dest, "wb") as f:
            total = int(r.headers.get("Content-Length") or 0)
            done, last = 0, 0.0
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if time.time() - last > 1:
                    last = time.time()
                    pct = " (%d%%)" % (done * 100 // total) if total else ""
                    sys.stdout.write("\r  [..] Downloaded %d MB%s   " % (done >> 20, pct))
                    sys.stdout.flush()
        sys.stdout.write("\r" + " " * 60 + "\r")
        return True
    except Exception as e:
        say("  [!]  Download failed: %s" % e)
        return False


# ----------------------------------------------------------------------------------------------- local HTTP
_LOCAL = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # never send localhost traffic to a proxy


def http_json(url: str, timeout: float = 3.0):
    try:
        with _LOCAL.open(url, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    except Exception:
        return None


def port_in_use(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


# ----------------------------------------------------------------------------------------------- saved choices
def load_env_file() -> None:
    """Apply choices saved by the installer (FORGEAI_* only) unless the environment already sets them."""
    try:
        text = ENV_FILE.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = (x.strip() for x in line.split("=", 1))
        if key.startswith("FORGEAI_") and key not in os.environ:
            os.environ[key] = value.strip('"')


def save_env(key: str, value: str | None) -> None:
    lines: list[str] = []
    try:
        lines = [ln for ln in ENV_FILE.read_text(encoding="utf-8", errors="replace").splitlines() if not ln.startswith(key + "=")]
    except OSError:
        pass
    if value is not None:
        lines.append("%s=%s" % (key, value))
    ENV_FILE.parent.mkdir(parents=True, exist_ok=True)
    ENV_FILE.write_text("\n".join(lines) + ("\n" if lines else ""), encoding="utf-8")


# ----------------------------------------------------------------------------------------------- Ollama
def ollama_url() -> str:
    return os.environ.get("FORGEAI_OLLAMA_URL", DEFAULT_OLLAMA).rstrip("/")


def is_local(url: str) -> bool:
    return (urlparse(url).hostname or "").lower() in ("localhost", "127.0.0.1", "::1")


def find_ollama() -> str | None:
    found = shutil.which("ollama")
    if found:
        return found
    if IS_WIN:
        for base in (os.environ.get("LOCALAPPDATA", "") and os.path.join(os.environ["LOCALAPPDATA"], "Programs"),
                     os.environ.get("ProgramFiles")):
            if base and os.path.isfile(os.path.join(base, "Ollama", "ollama.exe")):
                return os.path.join(base, "Ollama", "ollama.exe")
    return None


def ollama_version(url: str) -> str | None:
    data = http_json(url + "/api/version")
    return str(data.get("version", "unknown")) if isinstance(data, dict) else None


def ollama_models(url: str) -> list[str]:
    data = http_json(url + "/api/tags", timeout=5)
    if not isinstance(data, dict):
        return []
    return [m.get("name", "") for m in data.get("models", []) if isinstance(m, dict)]


def model_installed(names: list[str], wanted: str) -> bool:
    full = wanted if ":" in wanted else wanted + ":latest"
    return any(n in (wanted, full) for n in names)


def start_ollama_server(exe: str, url: str, wait_s: int = 45) -> str | None:
    """Start `ollama serve` in the background and wait until it answers. Returns its version, or None."""
    info("Starting the Ollama service...")
    try:
        kwargs: dict = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        if IS_WIN:
            kwargs["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000   # detached, own group, no window
        else:
            kwargs["start_new_session"] = True
        subprocess.Popen([exe, "serve"], **kwargs)
    except OSError as e:
        say("  [!]  Could not start Ollama: %s" % e)
        return None
    deadline = time.time() + wait_s
    while time.time() < deadline:
        version = ollama_version(url)
        if version:
            return version
        time.sleep(1)
    return None


def install_ollama() -> bool:
    say("  Ollama (the local AI engine) is not installed. It is a large download, about 1.5 GB,")
    say("  and its installer will open - just follow it, no sign-in is needed.")
    if not IS_WIN:
        say("  Install Ollama from https://ollama.com/download and run this installer again.")
        return False
    info("Installing Ollama with winget...")
    if winget_install("Ollama.Ollama", interactive_installer=True) and find_ollama():
        return True
    info("Downloading the Ollama installer...")
    setup = Path(tempfile.gettempdir()) / "OllamaSetup.exe"
    if download(OLLAMA_SETUP_URL, setup):
        info("Opening the Ollama installer. Finish it, then this window continues by itself.")
        run([setup])
        refresh_path()
        if find_ollama():
            return True
    info("Opening the Ollama download page...")
    try:
        webbrowser.open(OLLAMA_PAGE)
    except Exception:
        pass
    if interactive():
        ask("  Install Ollama from the page that opened, then press Enter here to continue... ")
        refresh_path()
    return find_ollama() is not None


def ask_model(default: str) -> str:
    say()
    say("  Which model should ForgeAI use? Press Enter for %s," % default)
    say("  or type another Ollama model name, for example qwen2.5-coder:7b")
    while True:
        choice = ask("  Model [%s]: " % default, default)
        if MODEL_RE.match(choice):
            return choice
        say("  [!]  That is not a valid model name. Use letters, digits and . - _ / : only.")


def pull_model(exe: str, model: str, url: str) -> bool:
    env = dict(os.environ)
    if "FORGEAI_OLLAMA_URL" in os.environ:
        env["OLLAMA_HOST"] = url
    for attempt in (1, 2):
        info("Downloading %s%s - this can take several minutes the first time." % (model, "" if attempt == 1 else " (retrying, it resumes)"))
        code, _ = run([exe, "pull", model], env=env)
        if code == 0 and model_installed(ollama_models(url), model):
            return True
    return False


def configure_ollama(model: str, explicit: bool, args) -> str:
    url = ollama_url()
    local = is_local(url)
    if args.skip_ollama:
        info("Skipping Ollama setup as requested.")
        return model
    exe = find_ollama() if local else None
    if local and not exe:
        install_ollama()
        exe = find_ollama()
        if not exe:
            warn("Ollama is not installed yet. Install it from https://ollama.com/download, then run Start ForgeAI.bat.")
            return model
    if exe:
        ok("Ollama found: %s" % exe)
    version = ollama_version(url)
    if version is None and local and exe:
        version = start_ollama_server(exe, url)
    if version is None:
        warn("Ollama is not answering at %s. Start Ollama, then run Start ForgeAI.bat." % url)
        return model
    ok("Ollama %s is running at %s" % (version, url))
    DONE.append("Ollama %s" % version)

    if model_installed(ollama_models(url), model):
        ok("Model %s is already downloaded." % model)
        return model
    if interactive() and not args.yes and not explicit:
        model = ask_model(model)
        save_env("FORGEAI_MODEL", None if model == DEFAULT_MODEL else model)
        os.environ["FORGEAI_MODEL"] = model
        if model_installed(ollama_models(url), model):
            ok("Model %s is already downloaded." % model)
            return model
    if not (local and exe):
        warn("Model %s is not on the Ollama server at %s. Pull it there with: ollama pull %s" % (model, url, model))
        return model
    if pull_model(exe, model, url):
        ok("Model %s is ready." % model)
    else:
        warn("Could not download %s. Check your internet connection, then run: ollama pull %s" % (model, model))
    return model


# ----------------------------------------------------------------------------------------------- Python environment
def check_package() -> None:
    needed = ["backend/requirements.txt", "backend/app/main.py", "frontend/package.json", "frontend/src/main.tsx"]
    missing = [p for p in needed if not (ROOT / p).is_file()]
    if "Temp1_" in str(ROOT) or missing:
        raise Fail("The ForgeAI files are not all here%s." % (" (missing: %s)" % ", ".join(missing) if missing else ""),
                   "Right-click the downloaded ZIP, choose Extract All, and run Install ForgeAI.bat from the extracted folder.")
    ok("ForgeAI package found: %s" % ROOT)
    DONE.append("Package verified")


def setup_python_env() -> None:
    ok("Python %d.%d.%d" % sys.version_info[:3])
    running_from_venv = False
    try:
        running_from_venv = VENV.resolve() in Path(sys.executable).resolve().parents
    except OSError:
        pass
    healthy = VENV_PY.is_file() and run([VENV_PY, "-c", "import sys"], capture=True)[0] == 0
    if not healthy and not running_from_venv:
        if VENV.exists():
            info("The existing Python environment is damaged or was moved; rebuilding it.")
            shutil.rmtree(VENV, ignore_errors=True)
        info("Creating the Python environment...")
        code, out = run([sys.executable, "-m", "venv", VENV], capture=True)
        if code != 0 or not VENV_PY.is_file():
            raise Fail("Could not create the Python environment.\n" + out.strip()[-600:],
                       "Install Python 3.12 from https://www.python.org/downloads/ and run this again.")
    ok("Python environment ready.")

    info("Installing Python packages - a few minutes the first time...")
    run([VENV_PY, "-m", "pip", "install", "--disable-pip-version-check", "--no-input", "--upgrade", "pip",
         "--retries", "1", "--timeout", "15", "-q"])    # nice to have; never fatal
    req = BACKEND / "requirements.txt"
    for attempt in (1, 2, 3):
        code, _ = run([VENV_PY, "-m", "pip", "install", "--disable-pip-version-check", "--no-input",
                       "--progress-bar", "off", "-r", req])
        if code == 0:
            break
        if attempt < 3:
            info("Package download failed; trying again...")
            time.sleep(3)
    else:
        raise Fail("The Python packages could not be installed.",
                   "Check your internet connection (and any proxy or antivirus) and run Install ForgeAI.bat again.")
    ok("Python packages installed.")
    DONE.append("Python environment and packages")


def find_node() -> tuple[str, str] | None:
    node, npm = shutil.which("node"), shutil.which("npm")
    if IS_WIN and not (node and npm):
        for base in (os.environ.get("ProgramFiles"), os.environ.get("ProgramW6432"),
                     os.environ.get("LOCALAPPDATA") and os.path.join(os.environ["LOCALAPPDATA"], "Programs")):
            if base and os.path.isfile(os.path.join(base, "nodejs", "node.exe")) and os.path.isfile(os.path.join(base, "nodejs", "npm.cmd")):
                node, npm = os.path.join(base, "nodejs", "node.exe"), os.path.join(base, "nodejs", "npm.cmd")
                break
    if not (node and npm):
        return None
    code, out = run([node, "--version"], capture=True)
    m = re.match(r"v(\d+)", out.strip())
    if code != 0 or not m or int(m.group(1)) < 18:
        return None
    return node, npm


def build_ui() -> None:
    tools = find_node()
    if not tools:
        info("Node.js 18 or newer is needed once, to build the web interface.")
        if winget_install("OpenJS.NodeJS.LTS"):
            tools = find_node()
    if not tools:
        if (DIST / "index.html").is_file():
            warn("Node.js was not found, so the web interface was not rebuilt. Using the existing build.")
            return
        raise Fail("Node.js 18 or newer is required to build the web interface and could not be installed automatically.",
                   "Install the LTS version from https://nodejs.org, then run Install ForgeAI.bat again.")
    node, npm = tools
    ok("Node.js found: %s" % node)
    env = dict(os.environ)
    env["PATH"] = str(Path(node).parent) + os.pathsep + env.get("PATH", "")
    env.update(npm_config_fund="false", npm_config_audit="false", npm_config_update_notifier="false")

    info("Installing web interface packages...")
    for attempt in (1, 2):
        code, _ = run([npm, "install", "--no-audit", "--no-fund"], cwd=FRONTEND, env=env)
        if code == 0:
            break
        if attempt == 2:
            raise Fail("The web interface packages could not be installed.",
                       "Check your internet connection and run Install ForgeAI.bat again.")
        info("Download failed; trying again...")
        time.sleep(3)
    info("Building the web interface...")
    code, _ = run([npm, "run", "build:app"], cwd=FRONTEND, env=env)
    if code != 0 or not (DIST / "index.html").is_file():
        raise Fail("The web interface could not be built.", "Run Install ForgeAI.bat again; if it keeps failing, send the text above to Claude.")
    ok("Web interface built.")
    DONE.append("Web interface")


# ----------------------------------------------------------------------------------------------- initialize
INIT_CODE = r'''
from app.core.config import load_settings
from app.db.database import init_db
s = load_settings()
for d in (s.workspace_dir / "uploads", s.workspace_dir / "projects", s.data_dir / "projects",
          s.data_dir / "tools", s.data_dir / "uploads", s.data_dir / "logs"):
    d.mkdir(parents=True, exist_ok=True)
init_db(s.db_url)
import app.main   # self-check: everything the server needs imports cleanly
print("workspace=" + str(s.workspace_dir))
print("database=" + str(s.data_dir / "forgeai.db"))
'''


def initialize() -> None:
    code, out = run([VENV_PY, "-c", INIT_CODE], cwd=BACKEND, capture=True)
    if code != 0:
        raise Fail("ForgeAI could not initialize its storage.\n" + out.strip()[-900:],
                   "Run Install ForgeAI.bat again; if it keeps failing, send the text above to Claude.")
    for line in out.splitlines():
        if line.startswith("workspace="):
            ok("Workspace folder: " + line.split("=", 1)[1])
        elif line.startswith("database="):
            ok("Local database:   " + line.split("=", 1)[1])
    DONE.append("Storage, database and workspace")


# ----------------------------------------------------------------------------------------------- launch
def tail(path: Path, lines: int = 25) -> str:
    try:
        return "\n".join(path.read_text(encoding="utf-8", errors="replace").splitlines()[-lines:])
    except OSError:
        return "(no log yet)"


def open_browser(url: str) -> None:
    try:
        if IS_WIN:
            os.startfile(url)    # type: ignore[attr-defined]
        elif not webbrowser.open(url):
            say("  Open this address in your browser: " + url)
    except Exception:
        say("  Open this address in your browser: " + url)


def launch(no_browser: bool = False) -> int:
    load_env_file()
    refresh_path()
    port = int(os.environ.get("FORGEAI_PORT", "8000"))
    base = "http://127.0.0.1:%d" % port
    if not VENV_PY.is_file():
        raise Fail("ForgeAI is not installed yet.", "Run Install ForgeAI.bat first.")
    if not (DIST / "index.html").is_file():
        info("The web interface has not been built yet; building it now.")
        build_ui()

    url = ollama_url()
    if is_local(url) and ollama_version(url) is None:
        exe = find_ollama()
        if exe:
            if start_ollama_server(exe, url):
                ok("Ollama service started.")
            else:
                warn("Ollama did not start. ForgeAI will open, but chat needs Ollama running.")
        else:
            warn("Ollama is not installed. Run Install ForgeAI.bat to set it up.")

    health = http_json(base + "/api/health")
    if isinstance(health, dict) and health.get("api") == "ok":
        ok("ForgeAI is already running at %s" % base)
        if not no_browser:
            open_browser(base)
        time.sleep(2)
        return 0
    if port_in_use(port):
        raise Fail("Port %d is already used by another program." % port,
                   "Close that program, or set FORGEAI_PORT to another number (for example 8010) and start again.")

    LOGS.mkdir(parents=True, exist_ok=True)
    log = LOGS / "backend.log"
    if log.exists():
        try:
            os.replace(log, LOGS / "backend.previous.log")
        except OSError:
            pass
    env = dict(os.environ, PYTHONUTF8="1", PYTHONIOENCODING="utf-8")
    info("Starting the ForgeAI backend...")
    with open(log, "wb") as logfile:
        proc = subprocess.Popen([str(VENV_PY), "-m", "app.main"], cwd=str(BACKEND), env=env,
                                stdin=subprocess.DEVNULL, stdout=logfile, stderr=subprocess.STDOUT)
    health = None
    deadline = time.time() + 90
    while time.time() < deadline:
        if proc.poll() is not None:
            break
        health = http_json(base + "/api/health", timeout=2)
        if isinstance(health, dict) and health.get("api") == "ok":
            break
        health = None
        time.sleep(0.5)
    if health is None:
        if proc.poll() is None:
            proc.terminate()
        raise Fail("The ForgeAI backend did not start. Last lines of %s:\n\n%s" % (log, tail(log)),
                   "Run Install ForgeAI.bat again; if it keeps failing, send the text above to Claude.")
    ok("Backend is healthy.")
    o = health.get("ollama") or {}
    if o.get("connected"):
        ok("Ollama %s connected; default model: %s" % (o.get("version", ""), health.get("default_model")))
    else:
        warn("Ollama is not connected yet. Start it and the page will update by itself.")
    say()
    say("  ForgeAI is running at  %s" % base)
    say("  Keep this window open while you use ForgeAI. Close it, or press Ctrl+C, to stop.")
    if not no_browser:
        open_browser(base)
    try:
        proc.wait()
    except KeyboardInterrupt:
        say()
        say("  Stopping ForgeAI...")
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
        return 0
    if proc.returncode not in (0, None):
        say("  ForgeAI stopped unexpectedly. Last lines of %s:\n\n%s" % (log, tail(log)))
        return 1
    return 0


# ----------------------------------------------------------------------------------------------- install
def cmd_install(args) -> int:
    load_env_file()
    refresh_path()
    say()
    say("=" * 60)
    say("  Install ForgeAI")
    say("=" * 60)
    explicit = bool(args.model)
    model = args.model or os.environ.get("FORGEAI_MODEL") or DEFAULT_MODEL
    if not MODEL_RE.match(model):
        raise Fail("'%s' is not a valid model name." % model, "Use something like qwen2.5-coder:3b.")
    if explicit:
        save_env("FORGEAI_MODEL", None if model == DEFAULT_MODEL else model)
        os.environ["FORGEAI_MODEL"] = model

    step(1, "Download ForgeAI")
    check_package()
    step(2, "Install ForgeAI: Python, packages and the web interface")
    setup_python_env()
    build_ui()
    step(3, "Configure Ollama")
    model = configure_ollama(model, explicit, args)
    step(4, "Initialize ForgeAI")
    initialize()

    say()
    say("=" * 60)
    say("  ForgeAI is installed.")
    for item in DONE:
        say("    [OK] " + item)
    for item in WARNINGS:
        say("    [!]  " + item)
    say("=" * 60)
    if args.no_launch:
        say("  Start it any time with Start ForgeAI.bat")
        return 0
    step(5, "Launch ForgeAI")
    return launch(no_browser=args.no_browser)


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")    # type: ignore[attr-defined]
        except Exception:
            pass
    ap = argparse.ArgumentParser(description="ForgeAI installer and launcher")
    sub = ap.add_subparsers(dest="command", required=True)
    pi = sub.add_parser("install", help="install everything and launch ForgeAI")
    pi.add_argument("--model", help="Ollama model to download (default %s)" % DEFAULT_MODEL)
    pi.add_argument("--yes", action="store_true", help="never ask questions")
    pi.add_argument("--no-launch", action="store_true", help="install only")
    pi.add_argument("--no-browser", action="store_true", help="do not open the browser")
    pi.add_argument("--skip-ollama", action="store_true", help="do not install or configure Ollama")
    pl = sub.add_parser("launch", help="start ForgeAI")
    pl.add_argument("--no-browser", action="store_true", help="do not open the browser")
    args = ap.parse_args(argv)
    try:
        return cmd_install(args) if args.command == "install" else launch(no_browser=args.no_browser)
    except Fail as e:
        say()
        say("  [X] %s" % e)
        if e.hint:
            say("      %s" % e.hint)
        return 1
    except KeyboardInterrupt:
        say()
        say("  Cancelled.")
        return 1
    except Exception:
        text = traceback.format_exc()
        try:
            LOGS.mkdir(parents=True, exist_ok=True)
            (LOGS / "installer-error.log").write_text(text, encoding="utf-8")
        except OSError:
            pass
        say()
        say("  [X] Something unexpected went wrong:")
        say(text[-1200:])
        return 1


if __name__ == "__main__":
    sys.exit(main())
