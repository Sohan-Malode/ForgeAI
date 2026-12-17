"""One agent turn: classify -> plan -> run tools -> verify -> stream the answer.

Stdlib only; the provider, persistence and clock are injected so it is unit-testable.
SSE events: meta, planning, plan, step, verify, thinking, token, error, done, run.
"""
from __future__ import annotations
import asyncio
import time
from contextlib import aclosing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Optional

from ..services.chat_stream import stream_reply
from ..services.context import CHARS_PER_TOKEN, build_context
from ..services.sse import sse
from .intent import ACTION_ONLY, classify_intent
from ..projects.factory import MODIFY_STEP_TITLES, STEP_TITLES as PROJECT_STEPS
from ..toolkit.factory import STEP_TITLES, FactoryOutcome
from .planner import make_plan
from .tools import Tool, ToolResult

DETAIL_CHARS = 1500
TOOL_SOURCE_DETAIL_CHARS = 24_000  # generated source is capped at 20,000 characters
TOOL_TEST_DETAIL_CHARS = 8_000_000  # bounded sandbox outputs for generated tests and independent contract probes

ACTION_NOTE = ("This action is not available in the main chat agent. ForgeAI can currently inspect workspace files, "
               "but it cannot create or modify arbitrary workspace files or execute arbitrary Python scripts here unless a dedicated approval proposal tool is available. "
               "Planned steps are not executed and will not be reported as completed.")

INTENT_PROMPTS = {
    "analyze_files": "Tool results from the workspace are appended to the user's message. Answer using ONLY those results. "
                     "If a tool failed, say so plainly and do not guess the file's contents.",
    "debug": "Tool results from the workspace may be appended to the user's message. Base your diagnosis on them, and say if a file could not be read.",
    "repair_code": "A replacement file proposal was generated from the actual source and latest execution result. It is pending explicit approval and has NOT been applied. Report the proposal ID, path, and pending status. Do not claim the fix is installed or tested. The user must approve the replacement, then separately request and approve execution.",
    "execute_code": "A Python execution proposal was created and is pending explicit approval. It has NOT been executed. Report only the returned path, execution ID, and pending status. Tell the user to review and approve it in Workspace execution proposals. Never claim it ran.",
    "create_file": "A file-change proposal was generated and submitted for approval. It is NOT written yet. Report only the returned path, proposal ID, and pending status. Tell the user to review it in Workspace change proposals and approve it to apply. Never claim the file exists before approval.",
}
INTENT_PROMPTS["build_app"] = (
    "ForgeAI just ran a project-generation attempt; its real result is appended. Briefly describe what was built and how "
    "to try it (web projects: open the preview in the Projects page; Python projects: run it there). ForgeAI builds plain "
    "HTML/CSS/JavaScript websites and standard-library Python programs, so if the user asked for a framework such as React, "
    "say it was built without one. If it still has problems, say so plainly. Never claim anything beyond the result.")
INTENT_PROMPTS["modify_project"] = (
    "ForgeAI just ran a project-edit attempt; its real result is appended. Briefly say what changed and how to see it (web projects: "
    "the preview in the Projects page; Python projects: run it there). If the change did not work and was undone, or it still has "
    "problems, say so plainly. Never claim anything beyond the result.")
INTENT_PROMPTS["build_tool"] = (
    "ForgeAI just ran a tool-creation attempt; its real result is appended. Briefly explain what the tool does and how "
    "to use it, or why it failed. If it is a verification candidate, say package installation and tests are pending explicit "
    "approval in Tools and it cannot run. If it is a DRAFT, the user must review the code and separately approve it before it can "
    "run. Never claim it is installed, approved, or enabled unless the real result says so.")
DISABLED_PROMPT = ("The user turned this capability off in Settings (Permissions). Do NOT claim you did it. Briefly explain "
                   "what would have been done, and tell them they can turn it on in Settings under Permissions.")
ACTION_PROMPT = (
    "The requested operation is not available through the main chat agent in this turn. "
    "The only general-purpose workspace tools available to this agent are list_files, read_file, and find_files. "
    "They are read-only. Do NOT claim that llm_write_file, run_python_file, llm_file_exists, or any other "
    "unregistered tool exists or was invoked. Do NOT imply that a separate workspace/CLI feature can perform "
    "the requested operation unless an actual tool result in this turn proves it. "
    "Do NOT claim that files were created, changed, saved, executed, or verified. "
    "State plainly that this operation is unavailable in the current chat agent, then provide the useful code "
    "or instructions directly in the response if appropriate. Do not promise that the feature is coming. "
    "Any tool results appended below are the only authoritative evidence of operations performed."
)


@dataclass
class StepState:
    id: int
    title: str
    tool: Optional[str]
    args: dict
    status: str = "pending"     # pending | running | done | failed | blocked
    summary: str = ""
    output: str = ""
    duration_ms: int = 0

    def update(self) -> dict:
        detail_limit = (TOOL_SOURCE_DETAIL_CHARS if self.title == "Write the code" else
                        TOOL_TEST_DETAIL_CHARS if self.title == "Run the tests" else DETAIL_CHARS)
        return {"id": self.id, "status": self.status, "summary": self.summary, "args": self.args,
                "detail": self.output[:detail_limit], "duration_ms": self.duration_ms}

    def public(self) -> dict:
        return {"id": self.id, "title": self.title, "tool": self.tool, "args": self.args, **{
            k: v for k, v in self.update().items() if k != "id"}}


@dataclass
class RunState:
    intent: str
    goal: str
    planner: str
    note: Optional[str] = None
    status: str = "planning"    # planning | running | completed | partial | blocked | failed | cancelled
    steps: list[StepState] = field(default_factory=list)

    def public(self) -> dict:
        return {"intent": self.intent, "goal": self.goal, "planner": self.planner, "note": self.note,
                "status": self.status, "steps": [s.public() for s in self.steps]}

    def verify(self) -> dict:
        tools = [s for s in self.steps if s.tool]
        return {"passed": sum(s.status == "done" for s in tools), "failed": sum(s.status == "failed" for s in tools),
                "blocked": sum(s.status == "blocked" for s in self.steps), "total": len(self.steps)}

    def stop(self) -> None:
        """The user stopped the run (or the connection dropped): nothing may stay 'running'."""
        for s in self.steps:
            if s.status == "running":
                s.status, s.summary = "failed", "Stopped"
        self.status = "cancelled"

    def finalize(self, answered: bool) -> None:
        """Settle statuses after the answer. `answered` = the reply finished normally."""
        # A finished assistant response is not proof that an action ran.
        # Only a no-tool reasoning step may complete as part of the response.
        for s in self.steps:
            if s.status == "pending":
                if answered and s.tool is None and self.intent not in ACTION_ONLY:
                    s.status, s.summary = "done", "Completed in the assistant response"
                else:
                    s.status, s.summary = "blocked", "Not executed; no successful tool result was recorded"
        done = sum(s.status == "done" for s in self.steps)
        failed = sum(s.status == "failed" for s in self.steps)
        blocked = sum(s.status == "blocked" for s in self.steps)
        if not answered and any(s.status == "pending" for s in self.steps):
            self.status = "partial" if done else "failed"
        elif failed:
            self.status = "partial" if done else "failed"
        elif blocked:
            self.status = "partial" if done else "blocked"
        else:
            self.status = "completed"


def _args_label(args: dict) -> str:
    return ", ".join(f"{k}={v}" for k, v in args.items())


def tool_results_text(state: RunState, budget_chars: int) -> str:
    runs = [s for s in state.steps if s.tool and s.status in ("done", "failed")]
    if not runs:
        return ""
    share = max(300, budget_chars // len(runs))
    parts = []
    for s in runs:
        head = f"### {s.tool}({_args_label(s.args)})"
        if s.status == "failed":
            parts.append(f"{head}\nFAILED: {s.summary}")
        else:
            body = s.output if len(s.output) <= share else s.output[:share] + "\n[output shortened]"
            parts.append(f"{head}\n{body}")
    return "\n\n".join(parts)


async def run_agent_turn(*, provider: Any, model: str, user_text: str, history: list[tuple[str, str]],
                         system_prompt: str, workspace: Path, registry: dict[str, Tool], options: dict,
                         context_tokens: int, think: Optional[bool], save: Callable[[str], Optional[int]],
                         on_run: Optional[Callable[[RunState], None]] = None, meta: Optional[dict] = None,
                         tool_factory: Optional[Callable[[str, FactoryOutcome], AsyncIterator[tuple]]] = None,
                         project_factory: Optional[Callable[[str, FactoryOutcome], AsyncIterator[tuple]]] = None,
                         proposal_factory: Optional[Callable[[str], Any]] = None,
                         execution_factory: Optional[Callable[[str], Any]] = None,
                         repair_factory: Optional[Callable[[str], Any]] = None,
                         debug_factory: Optional[Callable[[str], Any]] = None,
                         modify_factory: Optional[Callable[[str, FactoryOutcome], AsyncIterator[tuple]]] = None,
                         focus_project: Optional[str] = None,
                         disabled: Optional[dict[str, str]] = None, turn_notes: Optional[list[str]] = None,
                         attachments_text: str = "", images: Optional[list[str]] = None,
                         tool_timeout: float = 30, plan_timeout: float = 90) -> AsyncIterator[str]:
    if meta:
        yield sse("meta", meta)
    can_modify = bool(modify_factory and focus_project)
    route = classify_intent(user_text, focus_project if can_modify else None)
    # Intents ForgeAI can really execute now are no longer "plan only".
    disabled = disabled or {}
    action_only = (ACTION_ONLY - ({"build_tool"} if tool_factory else set()) - ({"build_app"} if project_factory else set())
                   - ({"modify_project"} if can_modify else set()) - ({"create_file"} if proposal_factory else set())
                   - ({"execute_code"} if execution_factory else set()) - ({"repair_code"} if repair_factory else set()))
    factory = {"build_tool": tool_factory, "build_app": project_factory, "modify_project": modify_factory if can_modify else None}.get(route.intent)
    if route.intent in disabled:   # turned off in Settings: planned and explained, never executed
        factory = None
        action_only = action_only | {route.intent}
    state: Optional[RunState] = None
    answered = False
    try:
        tool_text = ""
        if route.needs_planning:
            yield sse("planning", {"intent": route.intent})
            if route.intent == "debug" and debug_factory and route.intent not in disabled:
                state = RunState(route.intent, " ".join(user_text.split())[:120], "direct-debug",
                                 "Read only the named source file and its latest recorded execution result; no related-file scan.",
                                 "running", [StepState(1, "Read source and latest execution result", None, {})])
                yield sse("plan", state.public())
                step = state.steps[0]
                step.status = "running"
                yield sse("step", step.update())
                try:
                    debug_data = await debug_factory(user_text)
                    import json as _json
                    tool_text = "Debug evidence (actual source and recorded execution result):\n" + _json.dumps(debug_data, ensure_ascii=False)
                    step.status, step.summary = "done", "Loaded the named source and latest execution evidence"
                    step.output = tool_text[:DETAIL_CHARS]
                except Exception as exc:
                    step.status, step.summary, step.output = "failed", "Could not load debugging evidence", str(exc)[:500]
                    tool_text = f"Debug evidence unavailable: {exc}"
                yield sse("step", step.update())
                yield sse("verify", state.verify())
                plan = None
            elif route.intent == "repair_code" and repair_factory and route.intent not in disabled:
                state = RunState(route.intent, " ".join(user_text.split())[:120], "repair-proposal",
                                 "A replacement proposal requires your approval. Execution requires a separate approval.",
                                 "running", [StepState(1, "Generate corrected replacement proposal", None, {})])
                yield sse("plan", state.public())
                step = state.steps[0]
                step.status = "running"
                yield sse("step", step.update())
                try:
                    proposal = await repair_factory(user_text)
                    import json as _json
                    tool_text = "Replacement proposal result (real API response):\n" + _json.dumps(proposal, ensure_ascii=False)
                    step.status = "done"
                    step.summary = f"Replacement proposal {proposal.get('id')} is pending for {proposal.get('path')}"
                    step.output = "The existing file has not been changed. Approve the replacement in Workspace change proposals."
                except Exception as exc:
                    step.status, step.summary, step.output = "failed", "Could not create a replacement proposal", str(exc)[:500]
                    tool_text = f"Replacement proposal failed: {exc}"
                yield sse("step", step.update())
                yield sse("verify", state.verify())
                plan = None
            elif route.intent == "execute_code" and execution_factory and route.intent not in disabled:
                state = RunState(route.intent, " ".join(user_text.split())[:120], "execution-proposal",
                                 "A Python execution request is awaiting your explicit approval. The file has not been run.",
                                 "running", [StepState(1, "Create Python execution approval request", None, {})])
                yield sse("plan", state.public())
                step = state.steps[0]
                step.status = "running"
                yield sse("step", step.update())
                try:
                    proposal = await execution_factory(user_text)
                    import json as _json
                    tool_text = "Python execution proposal result (real API response):\\n" + _json.dumps(proposal, ensure_ascii=False)
                    step.status = "done"
                    step.summary = f"Execution {proposal.get('id')} is pending approval for {proposal.get('path')}"
                    step.output = "The Python file has not been executed. Approve the request in Workspace execution proposals."
                except Exception as exc:
                    step.status = "failed"
                    step.summary = "Could not create a Python execution proposal"
                    step.output = str(exc)[:500]
                    tool_text = f"Python execution proposal failed: {exc}"
                yield sse("step", step.update())
                yield sse("verify", state.verify())
                plan = None
            elif route.intent == "create_file" and proposal_factory and route.intent not in disabled:
                state = RunState(route.intent, " ".join(user_text.split())[:120], "proposal",
                                 "Generated file content is awaiting your explicit approval.", "running",
                                 [StepState(1, "Generate file and submit approval proposal", None, {})])
                yield sse("plan", state.public())
                step = state.steps[0]
                step.status = "running"
                yield sse("step", step.update())
                try:
                    proposal = await proposal_factory(user_text)
                    import json as _json
                    tool_text = "Workspace change proposal result (real API response):\n" + _json.dumps(proposal, ensure_ascii=False)
                    step.status = "done"
                    step.summary = f"Proposal {proposal.get('id')} is pending approval for {proposal.get('path')}"
                    step.output = "The file has not been written. Approve the proposal in Workspace change proposals."
                except Exception as exc:
                    step.status = "failed"
                    step.summary = "Could not create a workspace proposal"
                    step.output = str(exc)[:500]
                    tool_text = f"Workspace proposal generation failed: {exc}"
                yield sse("step", step.update())
                yield sse("verify", state.verify())
                plan = None
            elif factory:
                is_tool, is_edit = route.intent == "build_tool", route.intent == "modify_project"
                note = ("Generated tools are saved as verification candidates when packages are needed, otherwise as drafts. "
                        "Candidates require package approval and passing tests; every tool then needs separate approval in Tools." if is_tool else
                        f"Changes stay inside the project '{focus_project}'. The previous version is kept, and the change is undone if it breaks a working project."
                        if is_edit else
                        "New projects are created in their own folder under workspace/projects. Python code runs only in a guarded sandbox.")
                titles = STEP_TITLES if is_tool else MODIFY_STEP_TITLES if is_edit else PROJECT_STEPS
                state = RunState(route.intent, " ".join(user_text.split())[:120], "factory", note, "running",
                                 [StepState(i + 1, t, None, {}) for i, t in enumerate(titles)])
                yield sse("plan", state.public())
                outcome = FactoryOutcome()
                async for idx, status, summary, detail, fargs in factory(user_text, outcome):
                    st = state.steps[idx - 1]
                    st.status, st.summary, st.output = status, summary, detail
                    if fargs:
                        st.args = fargs
                    yield sse("step", st.update())
                tool_text = outcome.summary_for_model
                yield sse("verify", state.verify())
                plan = None
            else:
                plan, source, note = await make_plan(provider, model, route.intent, user_text, workspace, registry,
                                                     options=options, timeout=plan_timeout)
                notes = [n for n in (note, disabled.get(route.intent) or (ACTION_NOTE if route.intent in action_only else None)) if n]
                state = RunState(route.intent, plan.goal or " ".join(user_text.split())[:120], source,
                                 " ".join(notes) or None, "running",
                                 [StepState(i + 1, s.title, s.tool, s.args) for i, s in enumerate(plan.steps)])
                yield sse("plan", state.public())

            for step in (state.steps if plan else []):
                if step.tool is None:
                    if route.intent in action_only:
                        step.status = "blocked"
                        step.summary = "Not available yet"
                        yield sse("step", step.update())
                    continue  # otherwise it is performed by the final answer
                step.status = "running"
                yield sse("step", step.update())
                t0 = time.monotonic()
                try:
                    res = await asyncio.wait_for(
                        asyncio.to_thread(registry[step.tool].execute, step.args, workspace), tool_timeout)
                except asyncio.TimeoutError:
                    res = ToolResult(False, f"Timed out after {tool_timeout:g}s")
                step.duration_ms = int((time.monotonic() - t0) * 1000)
                step.status, step.summary, step.output = ("done" if res.ok else "failed"), res.summary, res.output
                yield sse("step", step.update())

            if plan:
                yield sse("verify", state.verify())
                tool_text = tool_results_text(state, int(context_tokens * CHARS_PER_TOKEN * 0.35))

        # The system prompt stays identical every turn so Ollama can reuse its cached prompt start;
        # per-turn instructions and tool results are appended to the newest user message instead.
        instruction = (DISABLED_PROMPT if route.intent in disabled else ACTION_PROMPT if route.intent in action_only
                       else INTENT_PROMPTS.get(route.intent, ""))  # "not available" wins
        convo = list(history)
        if (tool_text or instruction or turn_notes or attachments_text) and convo:
            role, content = convo[-1]
            extra = ""
            if attachments_text:
                extra += ("\n\n---\nFiles the user attached (their real contents; answer from them and do not invent anything beyond them):\n"
                          + attachments_text)
            if tool_text:
                extra += ("\n\n---\nResults from tools ForgeAI ran in the workspace "
                          "(real output; do not invent anything beyond it):\n" + tool_text)
            if turn_notes:
                extra += "\n\n---\nContext for this turn:\n" + "\n".join(f"- {n}" for n in turn_notes)
            if instruction:
                extra += "\n\n---\nInstructions for this turn: " + instruction
            convo[-1] = (role, content + extra)
        ctx = build_context(system_prompt, convo, context_tokens)
        if images and ctx.messages[-1]["role"] == "user":
            ctx.messages[-1]["images"] = images   # base64 pictures for a vision-capable model

        async with aclosing(stream_reply(provider, model, ctx.messages, options=options, save=save, think=think)) as inner:
            async for ev in inner:
                if ev.startswith("event: done"):
                    answered = True
                yield ev
        if state:
            state.finalize(answered)
            yield sse("run", state.public())
    except BaseException:
        if state and state.status in ("planning", "running"):
            state.stop()
        raise
    finally:
        if on_run and state:
            try:
                on_run(state)
            except Exception:  # persistence problems must never break the chat
                pass
