"""Validated, runtime-editable settings and permissions. Stdlib only (the API layer persists and applies them)."""
from __future__ import annotations
import re
from dataclasses import dataclass, fields, replace
from typing import Any
from urllib.parse import urlparse

from ..core.config import Settings

MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,99}$")
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}

FIELDS: list[dict] = [
    {"key": "default_model", "label": "Default model", "type": "string", "help": "Used for new messages unless you pick another one in the message box."},
    {"key": "ollama_url", "label": "Ollama address", "type": "url", "help": "Where Ollama is listening. Only this computer is allowed unless you turn on remote access under Permissions."},
    {"key": "context_tokens", "label": "Context window (tokens)", "type": "int", "min": 1024, "max": 32768, "help": "How much of the conversation the model sees. Larger is slower on a CPU."},
    {"key": "tool_run_timeout_s", "label": "Tool time limit (seconds)", "type": "int", "min": 1, "max": 60, "help": "A generated tool is stopped after this long."},
    {"key": "project_run_timeout_s", "label": "Program time limit (seconds)", "type": "int", "min": 5, "max": 120, "help": "A generated program is stopped after this long."},
    {"key": "project_test_timeout_s", "label": "Test time limit (seconds)", "type": "int", "min": 10, "max": 300, "help": "A project's unit tests are stopped after this long."},
    {"key": "tool_gen_timeout_s", "label": "Tool writing time limit (seconds)", "type": "int", "min": 60, "max": 1800, "help": "How long the model may take to write one tool."},
    {"key": "project_gen_timeout_s", "label": "Project writing time limit (seconds)", "type": "int", "min": 60, "max": 3600, "help": "How long the model may take for one writing pass of a project."},
]
EDITABLE = {f["key"]: f for f in FIELDS}


@dataclass(frozen=True)
class Permissions:
    allow_tool_creation: bool = True
    allow_project_generation: bool = True
    allow_program_runs: bool = True
    allow_package_installs: bool = True
    allow_memory: bool = True
    allow_file_attachments: bool = True
    allow_remote_ollama: bool = False
    allow_parallel_chats: bool = False
    allow_workspace_changes: bool = False
    allow_approved_python_runs: bool = False


PERMISSION_FIELDS: list[dict] = [
    {"key": "allow_tool_creation", "label": "Create tools", "help": "ForgeAI may write new tools. They are always saved as drafts that you approve."},
    {"key": "allow_project_generation", "label": "Create projects", "help": "ForgeAI may write websites and programs into their own folders in the workspace."},
    {"key": "allow_program_runs", "label": "Run generated code", "help": "Tools and project programs may be run and tested in the sandbox. Turn off to only read and view."},
    {"key": "allow_package_installs", "label": "Install packages", "help": "A tool that needs extra Python packages may install them after you approve it."},
    {"key": "allow_memory", "label": "Use memory", "help": "Remember notes you ask it to keep (\u201cremember that \u2026\u201d) and use them in every chat."},
    {"key": "allow_file_attachments", "label": "Attach files", "help": "Upload PDF, Word, Excel, CSV, JSON, text and image files to chat. Files stay on this computer and are read in an isolated process."},
    {"key": "allow_parallel_chats", "label": "Run several chats at once", "help": "Off: one chat works at a time and new requests wait. On: you can start a request in another chat (or a new chat) while one is still running. Ollama may queue them, and on a CPU each reply is slower while two are running."},
    {"key": "allow_workspace_changes", "label": "Approve workspace file changes", "help": "Allow ForgeAI to propose creating or replacing files in the workspace. Every change still requires your explicit approval."},
    {"key": "allow_approved_python_runs", "label": "Approve Python file execution", "help": "Allow ForgeAI to request execution of a workspace Python file. Every execution requires separate explicit approval. This is restricted execution, not a hardened OS sandbox."},
    {"key": "allow_remote_ollama", "label": "Allow a remote Ollama address", "help": "Off keeps everything on this computer. Turn on only if Ollama runs on another machine you trust."},
]
PERMISSION_KEYS = {f.name for f in fields(Permissions)}


def current_values(s: Settings) -> dict[str, Any]:
    return {k: getattr(s, k) for k in EDITABLE}


def apply_settings(base: Settings, values: dict[str, Any]) -> Settings:
    return replace(base, **{k: v for k, v in values.items() if k in EDITABLE})


def validate_update(values: dict[str, Any], perms: dict[str, Any], allow_remote: bool) -> tuple[dict[str, Any], dict[str, bool], list[str]]:
    """Returns (clean_values, clean_permissions, errors). A value of None means 'back to the default'."""
    errs: list[str] = []
    clean_v: dict[str, Any] = {}
    clean_p: dict[str, bool] = {}
    for k, v in perms.items():
        if k not in PERMISSION_KEYS:
            errs.append(f"Unknown permission: {k}")
        elif not isinstance(v, bool):
            errs.append(f"{k} must be true or false")
        else:
            clean_p[k] = v
    allow_remote = clean_p.get("allow_remote_ollama", allow_remote)
    for k, v in values.items():
        f = EDITABLE.get(k)
        if f is None:
            errs.append(f"Unknown setting: {k}")
        elif v is None:
            clean_v[k] = None
        elif f["type"] == "int":
            if isinstance(v, bool) or not isinstance(v, int) or not f["min"] <= v <= f["max"]:
                errs.append(f"{f['label']} must be a whole number from {f['min']} to {f['max']}")
            else:
                clean_v[k] = v
        elif f["type"] == "string":
            if not isinstance(v, str) or not MODEL_RE.fullmatch(v.strip()):
                errs.append(f"{f['label']} must be a model name such as qwen2.5-coder:3b")
            else:
                clean_v[k] = v.strip()
        else:  # url
            err = _check_url(v, allow_remote)
            if err:
                errs.append(err)
            else:
                clean_v[k] = v.strip().rstrip("/")
    return clean_v, clean_p, errs


def _check_url(v: Any, allow_remote: bool) -> str | None:
    if not isinstance(v, str) or len(v) > 200:
        return "Ollama address must be a web address such as http://127.0.0.1:11434"
    try:
        u = urlparse(v.strip())
        host = u.hostname
        u.port  # raises ValueError for a bad port
    except ValueError:
        return "Ollama address is not valid"
    if u.scheme not in ("http", "https") or not host:
        return "Ollama address must start with http:// or https://"
    if u.username or u.password or u.query or u.fragment or u.path not in ("", "/"):
        return "Ollama address must be just a host and port, for example http://127.0.0.1:11434"
    if host not in LOCAL_HOSTS and not allow_remote:
        return "That address is not on this computer. Turn on \u201cAllow a remote Ollama address\u201d under Permissions first."
    return None
