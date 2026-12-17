import re

def make_title(text: str, limit: int = 48) -> str:
    """Conversation title from the first user message."""
    t = re.sub(r"[`*_#>\[\]]", "", text)
    t = re.sub(r"\s+", " ", t).strip()
    if not t:
        return "New chat"
    if len(t) <= limit:
        return t
    cut = t[:limit].rsplit(" ", 1)[0] or t[:limit]
    return cut.rstrip(".,;:!?") + "…"
