"""Pure parsing of Ollama's /api/chat NDJSON stream (testable without httpx)."""
import json
from .base import ProviderError, StreamChunk


def parse_chat_line(line: str) -> tuple[list[StreamChunk], bool]:
    """Return (chunks, done). Raises ProviderError on an error line or bad JSON."""
    line = line.strip()
    if not line:
        return [], False
    try:
        obj = json.loads(line)
    except json.JSONDecodeError as e:
        raise ProviderError(f"Malformed response from Ollama: {e}") from e
    if obj.get("error"):
        raise ProviderError(str(obj["error"]))
    msg = obj.get("message") or {}
    chunks: list[StreamChunk] = []
    if msg.get("thinking"):
        chunks.append(StreamChunk("thinking", msg["thinking"]))
    if msg.get("content"):
        chunks.append(StreamChunk("content", msg["content"]))
    done = bool(obj.get("done"))
    if done and isinstance(obj.get("prompt_eval_count"), int):
        sec = lambda k: round((obj.get(k) or 0) / 1e9, 1)  # noqa: E731  (Ollama reports nanoseconds)
        chunks.append(StreamChunk("stats", "", {
            "prompt_tokens": obj["prompt_eval_count"], "prompt_s": sec("prompt_eval_duration"),
            "reply_tokens": obj.get("eval_count") or 0, "reply_s": sec("eval_duration"), "load_s": sec("load_duration")}))
    return chunks, done
