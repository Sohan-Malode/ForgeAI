"""ForgeAI configuration. Stdlib only so it can be imported anywhere.

Everything is local-first: the API binds to 127.0.0.1 and talks to a local Ollama.
"""
from __future__ import annotations
import os
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]  # .../ForgeAI


@dataclass(frozen=True)
class Settings:
    host: str = "127.0.0.1"          # never 0.0.0.0 by default
    port: int = 8000
    ollama_url: str = "http://127.0.0.1:11434"
    default_model: str = "qwen2.5-coder:3b"
    workspace_dir: Path = field(default_factory=lambda: ROOT / "workspace")
    data_dir: Path = field(default_factory=lambda: ROOT / "data")
    allowed_origins: tuple[str, ...] = (
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    )
    tool_timeout_s: int = 30        # built-in (read-only) tools
    tool_run_timeout_s: int = 10    # generated tools, per call
    tool_gen_timeout_s: int = 300   # one model call while generating a tool (slow on CPU)
    project_gen_timeout_s: int = 900   # writing a whole project can take several minutes on a CPU
    project_test_timeout_s: int = 60
    project_run_timeout_s: int = 30
    context_tokens: int = 4096   # num_ctx sent to Ollama; also the history-trimming budget

    @property
    def db_url(self) -> str:
        return f"sqlite:///{(self.data_dir / 'forgeai.db').as_posix()}"


def load_settings() -> Settings:
    env = os.environ.get
    s = Settings(
        port=int(env("FORGEAI_PORT", "8000")),
        ollama_url=env("FORGEAI_OLLAMA_URL", "http://127.0.0.1:11434"),
        default_model=env("FORGEAI_MODEL", "qwen2.5-coder:3b"),
        workspace_dir=Path(env("FORGEAI_WORKSPACE", str(ROOT / "workspace"))).resolve(),
        data_dir=Path(env("FORGEAI_DATA", str(ROOT / "data"))).resolve(),
        context_tokens=int(env("FORGEAI_CTX", "4096")),
    )
    s.workspace_dir.mkdir(parents=True, exist_ok=True)
    s.data_dir.mkdir(parents=True, exist_ok=True)
    return s
