import json

def sse(event: str, data: dict) -> str:
    """One Server-Sent Event. json.dumps escapes newlines, so data stays on one line."""
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"
