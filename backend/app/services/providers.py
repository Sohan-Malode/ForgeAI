"""Modular AI provider interface. Ollama is the default; add more local
providers by subclassing AIProvider."""
from __future__ import annotations
from abc import ABC, abstractmethod
from typing import AsyncIterator
import asyncio
import httpx
from .base import ProviderError, StreamChunk
from .ollama_protocol import parse_chat_line

__all__ = ["AIProvider", "OllamaProvider", "ProviderError", "StreamChunk"]


class AIProvider(ABC):
    name: str

    @abstractmethod
    async def status(self) -> dict: ...
    @abstractmethod
    async def list_models(self) -> list[dict]: ...
    @abstractmethod
    def stream_plain(self, model: str, messages: list[dict], **opts) -> AsyncIterator[str]: ...
    @abstractmethod
    async def complete_json(self, model: str, messages: list[dict], schema: dict, **opts) -> str: ...
    @abstractmethod
    def stream_chat(self, model: str, messages: list[dict], *, think: bool | None = None, **opts) -> AsyncIterator[StreamChunk]: ...


class OllamaProvider(AIProvider):
    name = "ollama"

    def __init__(self, base_url: str):
        self.base_url = base_url.rstrip("/")
        self._cap_cache: dict[str, set[str]] = {}

    async def status(self) -> dict:
        try:
            async with httpx.AsyncClient(timeout=3) as c:
                r = await c.get(f"{self.base_url}/api/version")
                r.raise_for_status()
                return {"connected": True, "version": r.json().get("version"), "url": self.base_url}
        except Exception as e:  # report honestly, never fake
            return {"connected": False, "error": f"{type(e).__name__}: {e}", "url": self.base_url}

    async def list_models(self) -> list[dict]:
        try:
            async with httpx.AsyncClient(timeout=5) as c:
                r = await c.get(f"{self.base_url}/api/tags")
                r.raise_for_status()
        except Exception as e:
            raise ProviderError(f"Cannot reach Ollama at {self.base_url}: {e}") from e
        raw = r.json().get("models", [])
        caps = await asyncio.gather(*(self._capabilities(m["name"]) for m in raw))
        return [
            {"name": m["name"], "size": m.get("size"), "modified_at": m.get("modified_at"), "thinking": "thinking" in c, "vision": "vision" in c}
            for m, c in zip(raw, caps)
        ]

    async def _capabilities(self, name: str) -> set[str]:
        """What Ollama says the model can do (e.g. 'thinking', 'vision'). Empty if unknown; failures are not cached."""
        if name in self._cap_cache:
            return self._cap_cache[name]
        try:
            async with httpx.AsyncClient(timeout=5) as c:
                r = await c.post(f"{self.base_url}/api/show", json={"model": name})
                r.raise_for_status()
                caps = set(r.json().get("capabilities") or [])
        except Exception:
            return set()
        self._cap_cache[name] = caps
        return caps

    async def _supports_thinking(self, name: str) -> bool:
        return "thinking" in await self._capabilities(name)

    async def supports_vision(self, name: str) -> bool:
        return "vision" in await self._capabilities(name)

    def clear_caches(self) -> None:
        self._cap_cache.clear()

    async def stream_plain(self, model: str, messages: list[dict], **opts) -> AsyncIterator[str]:
        """Stream plain text (code). Reasoning models are told not to think first, which would only add minutes."""
        think = False if await self._supports_thinking(model) else None
        async for ch in self.stream_chat(model, messages, think=think, **opts):
            if ch.kind == "content":
                yield ch.text

    async def complete_json(self, model: str, messages: list[dict], schema: dict, **opts) -> str:
        """One non-streaming call constrained to a JSON schema (used by the planner)."""
        payload = {"model": model, "messages": messages, "stream": False, "format": schema,
                   "keep_alive": "10m", "options": {"temperature": 0, **opts}}
        if await self._supports_thinking(model):
            payload["think"] = False  # planning must be quick; reasoning models would otherwise think first
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(10, read=360)) as c:
                r = await c.post(f"{self.base_url}/api/chat", json=payload)
        except httpx.HTTPError as e:
            raise ProviderError(f"Ollama connection failed: {e}") from e
        if r.status_code != 200:
            raise ProviderError(f"Ollama {r.status_code}: {r.text[:300]}")
        return (r.json().get("message") or {}).get("content", "")

    async def stream_chat(self, model: str, messages: list[dict], *, think: bool | None = None, **opts) -> AsyncIterator[StreamChunk]:
        payload = {"model": model, "messages": messages, "stream": True,
                   "keep_alive": "10m", "options": opts}
        if think is not None:  # only sent when the user chose; non-thinking models never receive it
            payload["think"] = think
        try:
            # read timeout is per-chunk: a slow CPU model may pause a while before the first token
            async with httpx.AsyncClient(timeout=httpx.Timeout(10, read=300)) as c:
                async with c.stream("POST", f"{self.base_url}/api/chat", json=payload) as r:
                    if r.status_code != 200:
                        body = (await r.aread()).decode("utf-8", "replace")
                        raise ProviderError(f"Ollama {r.status_code}: {body[:300]}")
                    async for line in r.aiter_lines():
                        chunks, done = parse_chat_line(line)
                        for ch in chunks:
                            yield ch
                        if done:
                            return
        except httpx.HTTPError as e:
            raise ProviderError(f"Ollama connection failed: {e}") from e
