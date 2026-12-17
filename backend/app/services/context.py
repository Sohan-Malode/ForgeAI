"""Context-window management: keep the newest messages that fit the token budget."""
from dataclasses import dataclass
from typing import Sequence

CHARS_PER_TOKEN = 3  # conservative: code and non-English text tokenise worse than prose
GRID = 6  # history may only start at a multiple of GRID (even) messages; see build_context


def estimate_tokens(text: str) -> int:
    return -(-len(text) // CHARS_PER_TOKEN)


@dataclass
class ContextResult:
    messages: list[dict]
    dropped: int  # older messages left out to fit the budget


def build_context(system: str, history: Sequence[tuple[str, str]], max_tokens: int,
                  reply_reserve: int = 1024) -> ContextResult:
    """Keep the newest messages that fit. The window may only start on a fixed grid (0, 6, 12, ...), so the
    start of the prompt stays identical for several turns in a row. Ollama can then reuse its cached work on
    that unchanged start instead of re-reading the whole history every turn (the main cause of slow replies in
    long chats on a CPU). The cost is that up to GRID-1 extra old messages are dropped when the window moves."""
    n = len(history)
    if n == 0:
        return ContextResult([{"role": "system", "content": system}], 0)
    budget = max(256, max_tokens - reply_reserve - estimate_tokens(system))
    suffix = [0] * (n + 1)
    for i in range(n - 1, -1, -1):
        suffix[i] = suffix[i + 1] + estimate_tokens(history[i][1]) + 4  # +4: per-message overhead
    start = n - 1
    for cand in [*range(0, n, GRID), n - 1]:
        if suffix[cand] <= budget:
            start = cand
            break
    while start < n - 1 and history[start][0] != "user":  # never start the thread on an assistant turn
        start += 1
    kept = list(history[start:])
    if suffix[start] > budget and len(kept) == 1:  # the newest message alone is too large: truncate it
        role, content = kept[0]
        kept = [(role, content[: budget * CHARS_PER_TOKEN - 60] + "\n[message truncated to fit the context window]")]
    dropped = start
    msgs = [{"role": "system", "content": system}] + [{"role": r, "content": c} for r, c in kept]
    return ContextResult(msgs, dropped)
