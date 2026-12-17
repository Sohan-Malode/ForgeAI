"""Project-specific context: when a message names one of the user's projects, tell the model about it. Stdlib only."""
from __future__ import annotations
import re
from typing import Sequence

from .intent import PROJECT_NOUN, looks_like_edit


def mentioned_projects(text: str, names: Sequence[str], limit: int = 2) -> list[str]:
    found = []
    for name in names:
        words = [re.escape(name), re.escape(name.replace("-", " "))]
        if any(re.search(rf"(?<![\w-]){w}(?![\w-])", text, re.I) for w in words):
            found.append(name)
        if len(found) >= limit:
            break
    return found


def describe_project(m: dict) -> str:
    files = ", ".join(f["path"] for f in m.get("files", [])[:12])
    status = {"passing": "checks passing", "failing": "has problems", "unchecked": "not checked"}.get(m.get("status", ""), "")
    kind = "website" if m.get("kind") == "web" else "Python program"
    return f"Project '{m['name']}' ({kind}, {status}): {m.get('description', '')} Files: {files}. Folder: workspace/projects/{m['name']}."[:600]


def resolve_focus_project(text: str, history: Sequence[str], manifests: Sequence[dict]) -> str | None:
    """Which project is the user talking about? 1) one named in this message, 2) the one named most recently earlier in the
    conversation, 3) the most recently created or changed project, but only when the message reads like an edit of
    something built (so ordinary chat is never mistaken for a project change)."""
    if not manifests:
        return None
    names = [m["name"] for m in manifests]
    named = mentioned_projects(text, names, 1)
    if named:
        return named[0]
    for past in reversed(history):
        named = mentioned_projects(past, names, 1)
        if named:
            return named[0]
    if looks_like_edit(text) and PROJECT_NOUN.search(text):
        newest = max(manifests, key=lambda m: m.get("updated_at") or m.get("created_at") or "")
        return newest["name"]
    return None
