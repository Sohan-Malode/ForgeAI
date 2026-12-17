"""Types shared by AI providers. Stdlib only."""
from dataclasses import dataclass
from typing import Literal, Optional


class ProviderError(RuntimeError):
    """A provider (e.g. Ollama) could not complete the request."""


@dataclass(frozen=True)
class StreamChunk:
    kind: Literal["content", "thinking", "stats"]
    text: str
    data: Optional[dict] = None  # only for kind="stats"
