"""Streams one assistant reply as SSE events and persists it (also on cancel/error).

Stdlib only; persistence is injected as `save`, so this is unit-testable with a fake provider.
Events: meta, thinking, token, error, done.
"""
from typing import AsyncIterator, Callable, Optional, Protocol
from .base import ProviderError, StreamChunk
from .sse import sse


class ChatProvider(Protocol):
    def stream_chat(self, model: str, messages: list[dict], *, think: Optional[bool] = None, **opts) -> AsyncIterator[StreamChunk]: ...


async def stream_reply(provider: ChatProvider, model: str, messages: list[dict], *,
                       options: dict, save: Callable[[str], Optional[int]],
                       meta: Optional[dict] = None, think: Optional[bool] = None) -> AsyncIterator[str]:
    if meta:
        yield sse("meta", meta)
    parts: list[str] = []
    error: Optional[str] = None
    told_thinking = False
    try:
        async for chunk in provider.stream_chat(model, messages, think=think, **options):
            if chunk.kind == "stats":  # timing numbers for the UI; never stored
                yield sse("stats", chunk.data or {})
                continue
            if chunk.kind == "thinking":
                if not told_thinking:  # reasoning text is not shown or stored; just signal it
                    told_thinking = True
                    yield sse("thinking", {})
                continue
            parts.append(chunk.text)
            yield sse("token", {"t": chunk.text})
    except ProviderError as e:
        error = str(e)
    except BaseException:  # client disconnected / task cancelled: keep what was generated
        save("".join(parts))
        raise
    message_id = save("".join(parts))
    if error:
        yield sse("error", {"message": error, "message_id": message_id})
    else:
        yield sse("done", {"message_id": message_id})
