"""Turning attached files into text the model can use, within the context budget. Stdlib only."""
from __future__ import annotations
import os
import re
from typing import Sequence

_FILE_WORDS = re.compile(r"\b(files?|documents?|docs?|pdfs?|spreadsheets?|sheets?|csv|excel|attachments?|attached|images?|pictures?|photos?|"
                         r"pages?|sections?|slides?|tables?|columns?|rows?|report|paragraphs?)\b", re.I)


def needs_previous(text: str, names: Sequence[str]) -> bool:
    """Does a message without attachments refer to a file attached earlier in the conversation?"""
    if _FILE_WORDS.search(text):
        return True
    low = text.lower()
    return any(os.path.splitext(n)[0].lower() in low for n in names if len(os.path.splitext(n)[0]) >= 3)


def build_attachment_context(atts: Sequence[dict], budget_chars: int, vision: bool) -> tuple[str, list[dict]]:
    """Returns (text for the prompt, image attachments the model should look at). Text is shared fairly within the budget."""
    if not atts:
        return "", []
    with_text = [a for a in atts if a.get("kind") != "image"]
    share = max(600, budget_chars // max(1, len(with_text)))
    parts: list[str] = []
    images: list[dict] = []
    for a in atts:
        head = f"### {a['name']} ({a.get('summary', a.get('kind', ''))})"
        if a.get("kind") == "image":
            if vision:
                images.append(a)
                parts.append(head + "\nThe image is attached to this message for you to look at.")
            else:
                parts.append(head + "\nThe selected model cannot see images, so only the file details above are known. "
                             "Tell the user to pick a vision-capable model (for example llava or qwen2.5vl) in the model picker.")
            continue
        text = a.get("text", "")
        if len(text) > share:
            text = text[:share] + (f"\n[shortened to fit the context window: showing {share} of {len(a.get('text', ''))} characters. "
                                   "Tell the user a larger context size in Settings lets you read more.]")
        elif a.get("truncated"):
            text += "\n[the file was longer than ForgeAI reads; this is the beginning]"
        parts.append(head + "\n" + text)
    return "\n\n".join(parts), images
