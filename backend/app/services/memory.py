"""Memory notes: things the user asks ForgeAI to remember. Stdlib only.

Notes are plain text the user can read and delete in Settings. Anything that looks like a secret is refused,
because notes are sent to the model in every chat."""
from __future__ import annotations
import re
from dataclasses import dataclass

MAX_NOTES = 20
MAX_NOTE_CHARS = 300

_REMEMBER = re.compile(r"^\s*(?:please\s+)?remember\s*(?:that\b|:)\s*(.+?)\s*$", re.I | re.S)
_SECRET = re.compile(
    r"(password|passwd|passphrase|\bsecret\b|api[ _-]?key|access[ _-]?token|auth[ _-]?token|private key|\bssn\b|social security|"
    r"credit card|card number|\bcvv\b|\b[A-Za-z0-9+/=_-]{32,}\b|\b\d{12,19}\b)", re.I)


@dataclass(frozen=True)
class MemoryDecision:
    kind: str          # "none" | "save" | "refuse"
    text: str = ""
    reason: str = ""


def looks_secret(text: str) -> bool:
    return bool(_SECRET.search(text))


def clean_note(text: str) -> str:
    return " ".join(text.split())[:MAX_NOTE_CHARS]


def decide(message: str) -> MemoryDecision:
    """Is this message an explicit request to remember something?"""
    m = _REMEMBER.match(message.strip())
    if not m or message.strip().endswith("?"):
        return MemoryDecision("none")
    note = clean_note(m.group(1))
    if len(note) < 3:
        return MemoryDecision("none")
    if looks_secret(note):
        return MemoryDecision("refuse", reason="it looks like a password, key or other secret")
    return MemoryDecision("save", note)


def memory_block(notes: list[str]) -> str:
    if not notes:
        return ""
    return "\n\nThings the user asked you to remember (apply them when relevant):\n" + "\n".join(f"- {n}" for n in notes[:MAX_NOTES])
