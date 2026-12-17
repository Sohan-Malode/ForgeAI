"""Approved, enabled user tools exposed to the agent next to the built-ins."""
from __future__ import annotations
import json
from pathlib import Path

from ..agent.tools import ToolResult, get_registry
from .sandbox import run_in_sandbox
from .spec import coerce_args
from .store import ToolStore


class SandboxedTool:
    """Same interface the orchestrator expects from a built-in Tool, but the code runs in the sandbox."""
    typed = True        # the planner passes arguments as a JSON object string (args_json)
    risk = "sandboxed"

    def __init__(self, store: ToolStore, manifest: dict, timeout: float):
        self.store, self.manifest, self.timeout = store, manifest, timeout
        self.name = manifest["name"]
        self.description = manifest["description"]
        self.params = {p["name"]: f"{p['type']}{'' if p.get('required', True) else ', optional'}: {p.get('description', '')}"
                       for p in manifest["params"]}

    def execute(self, args: dict, root: Path) -> ToolResult:
        clean, err = coerce_args(self.manifest["params"], args)
        if err:
            return ToolResult(False, err)
        deps = self.store.deps_dir(self.name) if self.manifest.get("deps_installed") else None
        r = run_in_sandbox(self.store.tool_dir(self.name), clean, timeout=self.timeout, deps_dir=deps)
        self.store.add_history(self.name, {"kind": "run", "source": "agent", "ok": r.ok, "args": clean,
                                           "summary": "ok" if r.ok else (r.error or "failed"), "duration_ms": r.duration_ms})
        if not r.ok:
            return ToolResult(False, r.error or "The tool failed")
        out = json.dumps(r.result, ensure_ascii=False, indent=2)
        return ToolResult(True, f"{self.name} returned a result", out[:20000])


def build_registry(store: ToolStore | None, timeout: float = 10, include_user_tools: bool = True) -> dict:
    reg: dict = dict(get_registry())
    if store is not None and include_user_tools:
        for m in store.list():
            if m.get("status") == "approved" and m.get("enabled") and m["name"] not in reg:
                reg[m["name"]] = SandboxedTool(store, m, timeout)
    return reg
