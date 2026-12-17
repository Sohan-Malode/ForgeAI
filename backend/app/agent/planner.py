"""Turns a request into an execution plan: one JSON-schema LLM call, strict validation, safe fallbacks."""
from __future__ import annotations
import asyncio
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..core.security import SecurityError, safe_join
from ..services.base import ProviderError
from .intent import ACTION_ONLY, named_paths
from .tools import Tool

MAX_STEPS = 6


@dataclass
class PlanStep:
    title: str
    tool: str | None = None
    args: dict[str, Any] = field(default_factory=dict)


@dataclass
class Plan:
    goal: str
    steps: list[PlanStep]


def plan_schema(registry: dict[str, Tool]) -> dict:
    return {
        "type": "object",
        "properties": {
            "goal": {"type": "string"},
            "steps": {
                "type": "array",
                "maxItems": MAX_STEPS,
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "tool": {"type": "string", "enum": [*registry.keys(), "none"]},
                        "path": {"type": "string"},
                        "pattern": {"type": "string"},
                        "args_json": {"type": "string"},
                    },
                    "required": ["title", "tool"],
                },
            },
        },
        "required": ["goal", "steps"],
    }


def workspace_snapshot(root: Path, max_items: int = 60, depth: int = 2) -> str:
    """Compact listing of the workspace so the planner can name real paths."""
    root = root.resolve()
    lines: list[str] = []

    def walk(d: Path, level: int) -> None:
        try:
            entries = sorted(d.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower()))
        except OSError:
            return
        for p in entries:
            if len(lines) >= max_items:
                return
            if p.name.startswith(".") or p.is_symlink():
                continue
            rel = p.relative_to(root).as_posix()
            if p.is_dir():
                lines.append(rel + "/")
                if level < depth:
                    walk(p, level + 1)
            else:
                lines.append(rel)

    walk(root, 1)
    return "\n".join(lines) if lines else "(the workspace is empty)"


def planner_messages(intent: str, text: str, snapshot: str, registry: dict[str, Tool]) -> list[dict]:
    def line(t: Any) -> str:
        sig = ", ".join(t.params)
        extra = " Pass its arguments as a JSON object string in args_json." if getattr(t, "typed", False) else ""
        return f"- {t.name}({sig}): {t.description}{extra}"
    tools = "\n".join(line(t) for t in registry.values())
    system = (
        "You are the planning module of ForgeAI, a local assistant. Break the user's request into a short plan.\n"
        f"Available tools (read-only):\n{tools}\n"
        "Rules:\n"
        f"- At most {MAX_STEPS} steps, each with a short imperative title.\n"
        '- A step that needs no tool uses tool "none".\n'
        "- Only use file paths that appear in the workspace listing or that the user named.\n"
        "- ForgeAI's main chat agent is read-only: it cannot create, edit, move or delete arbitrary workspace files, or run arbitrary code. For such requests, plan the steps "
        'that would be needed with tool "none"; use tools only to inspect existing files.\n'
        f"Detected intent: {intent}\n"
        f"Workspace listing:\n{snapshot}"
    )
    return [{"role": "system", "content": system}, {"role": "user", "content": text[:2000]}]


def parse_plan(raw: str, registry: dict[str, Tool]) -> Plan | None:
    """Validate model output. Returns None unless it yields at least one usable step."""
    try:
        obj: Any = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(obj, dict) or not isinstance(obj.get("steps"), list):
        return None
    steps: list[PlanStep] = []
    for s in obj["steps"][:MAX_STEPS]:
        if not isinstance(s, dict):
            continue
        title = str(s.get("title") or "").strip()[:120]
        if not title:
            continue
        tool = s.get("tool")
        tool = tool if isinstance(tool, str) and tool in registry else None
        args: dict[str, Any] = {}
        if tool and getattr(registry[tool], "typed", False):
            raw_args = s.get("args_json")
            try:
                parsed = json.loads(raw_args) if isinstance(raw_args, str) and raw_args.strip() else {}
                args = parsed if isinstance(parsed, dict) else {"__error__": "args_json must be a JSON object"}
            except json.JSONDecodeError:
                args = {"__error__": "args_json is not valid JSON"}
        elif tool:
            args = {k: v.strip() for k in ("path", "pattern") if isinstance(v := s.get(k), str) and v.strip()}
        steps.append(PlanStep(title, tool, args))
    if not steps:
        return None
    goal = str(obj.get("goal") or "").strip()[:200]
    return Plan(goal, steps)


def sanitize_plan(plan: Plan, registry: dict[str, Tool]) -> list[str]:
    """Remove steps a small model often invents: tool calls missing a required argument, and exact duplicates.
    Returns human-readable notes about what was removed."""
    notes: list[str] = []
    seen: set[tuple[str, str]] = set()
    kept: list[PlanStep] = []
    for s in plan.steps:
        if s.tool:
            required = getattr(registry.get(s.tool), "required", ())
            missing = [r for r in required if not s.args.get(r)]
            if missing:
                notes.append(f"Dropped the step \"{s.title}\" because it gave no {' or '.join(missing)}.")
                continue
            key = (s.tool, json.dumps(s.args, sort_keys=True, default=str))
            if key in seen:
                notes.append(f"Dropped a duplicate \"{s.title}\" step.")
                continue
            seen.add(key)
        kept.append(s)
    plan.steps[:] = kept
    return notes


def _existing_named_files(text: str, workspace: Path) -> list[str]:
    found = []
    for p in named_paths(text):
        try:
            if safe_join(workspace, p).is_file():
                found.append(p)
        except SecurityError:
            continue
    return found


def ensure_named_files(plan: Plan, text: str, workspace: Path, registry: dict[str, Tool]) -> None:
    """If the user named a file that exists, guarantee the plan reads it (small models often forget)."""
    if "read_file" not in registry:
        return
    have = {s.args.get("path") for s in plan.steps if s.tool == "read_file"}
    missing = [p for p in _existing_named_files(text, workspace) if p not in have]
    for p in reversed(missing):
        plan.steps.insert(0, PlanStep(f"Read {p}", "read_file", {"path": p}))
    del plan.steps[MAX_STEPS:]


def fallback_plan(intent: str, text: str, workspace: Path, registry: dict[str, Tool]) -> Plan:
    goal = " ".join(text.split())[:120]
    steps: list[PlanStep] = []
    reads = _existing_named_files(text, workspace)
    for p in reads:
        steps.append(PlanStep(f"Read {p}", "read_file", {"path": p}))
    if not steps and intent in ("analyze_files", "organize_files", "modify_project", "debug") and "list_files" in registry:
        steps.append(PlanStep("List the workspace", "list_files", {"path": "."}))
    if intent in ACTION_ONLY:
        steps += [PlanStep("Clarify the requirements"), PlanStep("Design the structure"),
                  PlanStep("Create the files"), PlanStep("Test and fix errors")]
    elif intent in ("analyze_files", "debug"):
        steps.append(PlanStep("Answer from what was found"))
    return Plan(goal, steps)


async def make_plan(provider: Any, model: str, intent: str, text: str, workspace: Path,
                    registry: dict[str, Tool], *, options: dict | None = None,
                    timeout: float = 90) -> tuple[Plan, str, str | None]:
    """Returns (plan, source, note). source is "llm" or "fallback"; note explains a fallback."""
    msgs = planner_messages(intent, text, workspace_snapshot(workspace), registry)
    note = None
    try:
        raw = await asyncio.wait_for(
            provider.complete_json(model, msgs, plan_schema(registry), **{"num_predict": 600, **(options or {})}), timeout)
        plan = parse_plan(raw, registry)
        cleaned = sanitize_plan(plan, registry) if plan else []
        if plan and plan.steps:
            if intent in ("analyze_files", "debug", "modify_project", "organize_files"):
                ensure_named_files(plan, text, workspace, registry)
            return plan, "llm", " ".join(cleaned) or None
        note = "The model's plan could not be used, so a basic plan was drawn up instead."
    except asyncio.TimeoutError:
        note = "Planning took too long, so a basic plan was drawn up instead."
    except ProviderError as e:
        note = f"Planning failed ({e}); a basic plan was drawn up instead."
    return fallback_plan(intent, text, workspace, registry), "fallback", note
