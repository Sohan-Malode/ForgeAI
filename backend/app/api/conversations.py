"""Conversation CRUD and the streaming agent-chat endpoint."""
import asyncio
import hashlib
import json
import logging
import re
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..db.database import get_session, session_scope
from ..agent.orchestrator import RunState, run_agent_turn
from ..agent.tools import get_registry
from ..agent.intent import named_paths
from ..core.security import SecurityError, safe_join
from ..projects.factory import ProjectFactory
from ..toolkit.factory import ToolFactory
from ..toolkit.registry import build_registry
from ..agent.attachment_context import build_attachment_context, needs_previous
from ..agent.project_context import describe_project, mentioned_projects, resolve_focus_project
from ..db.models import AgentRun, Conversation, Memory, Message, MessageAttachment
from ..files.extract import extract
from ..files.store import ID_RE, UploadError
from ..services.context import CHARS_PER_TOKEN
from .guards import require
from .workspace_changes import ProposalBody, propose_change
from .workspace_executions import ExecutionBody, propose_execution
from ..services.memory import MAX_NOTES, decide as memory_decide, memory_block
from ..services.runs import RunBusy, RunManager
from ..services.titles import make_title

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/conversations", tags=["conversations"])

SYSTEM_PROMPT = (
    "You are ForgeAI, a local-first assistant running on the user's own computer through Ollama. "
    "Be clear, accurate and concise. Format answers in Markdown and put code in fenced code blocks "
    "with a language tag. ForgeAI itself (not you) can read workspace files, create tools and projects, and run them "
    "in a sandbox; whatever it actually did is reported in the results appended to the user's message. Never claim "
    "you created, changed or ran anything that is not reported there. If you are unsure, say so."
)


class MessageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    role: str
    content: str
    created_at: datetime


class ConversationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    title: str
    created_at: datetime


class ConversationDetail(ConversationOut):
    messages: list[MessageOut]


class RunOut(BaseModel):
    id: int
    user_message_id: int | None
    intent: str
    goal: str
    status: str
    planner: str
    note: str | None
    steps: list[dict]
    created_at: datetime


class ChatRequest(BaseModel):
    content: str = Field(min_length=1, max_length=20000)
    model: str | None = Field(default=None, pattern=r"^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,99}$")
    think: bool | None = None  # None = model default; only sent for models that support thinking
    attachments: list[str] = Field(default_factory=list, max_length=3)   # ids from POST /api/files

    @field_validator("attachments")
    @classmethod
    def valid_ids(cls, v: list[str]) -> list[str]:
        if not all(ID_RE.fullmatch(i) for i in v):
            raise ValueError("Invalid attachment id")
        return list(dict.fromkeys(v))

    @field_validator("content")
    @classmethod
    def not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("Message is empty")
        return v


def _get_or_404(db: Session, conv_id: int) -> Conversation:
    conv = db.get(Conversation, conv_id)
    if conv is None:
        raise HTTPException(404, "Conversation not found")
    return conv


@router.get("", response_model=list[ConversationOut])
def list_conversations(db: Session = Depends(get_session)):
    return db.scalars(select(Conversation).order_by(Conversation.id.desc()).limit(200)).all()


@router.post("", response_model=ConversationOut, status_code=201)
def create_conversation(db: Session = Depends(get_session)):
    conv = Conversation(title="New chat")
    db.add(conv)
    db.commit()
    return conv


@router.get("/{conv_id}", response_model=ConversationDetail)
def get_conversation(conv_id: int, db: Session = Depends(get_session)):
    return _get_or_404(db, conv_id)


@router.delete("/{conv_id}", status_code=204)
def delete_conversation(conv_id: int, request: Request, db: Session = Depends(get_session)):
    h = request.app.state.runs.get(conv_id)
    if h is not None and not h.finished:
        raise HTTPException(409, "ForgeAI is still working on this chat. Stop it first, then delete it.")
    db.delete(_get_or_404(db, conv_id))
    db.commit()


@router.get("/{conv_id}/attachments")
def list_attachments(conv_id: int, db: Session = Depends(get_session)):
    conv = _get_or_404(db, conv_id)
    return [{"message_id": a.message_id, "upload_id": a.upload_id, "name": a.name, "kind": a.kind, "size": a.size} for a in conv.attachments]


@router.get("/{conv_id}/runs", response_model=list[RunOut])
def list_runs(conv_id: int, db: Session = Depends(get_session)):
    conv = _get_or_404(db, conv_id)
    return [RunOut(id=r.id, user_message_id=r.user_message_id, intent=r.intent, goal=r.goal, status=r.status,
                   planner=r.planner, note=r.note, steps=json.loads(r.steps_json or "[]"), created_at=r.created_at)
            for r in conv.runs]


SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


def _busy_error(db_title: str | None) -> HTTPException:
    name = f"\u201c{db_title}\u201d" if db_title else "another chat"
    return HTTPException(409, f"ForgeAI is still working on {name}. Wait for it to finish, or stop it first.")


@router.get("/{conv_id}/stream")
async def attach_stream(conv_id: int, request: Request):
    """Re-attach to a run that is (or just was) in progress: replays every event so far, then follows live."""
    runs: RunManager = request.app.state.runs
    h = runs.get(conv_id)
    if h is None:
        raise HTTPException(404, "No run in progress for this conversation")
    return StreamingResponse(runs.subscribe(h), media_type="text/event-stream", headers=SSE_HEADERS)


@router.post("/{conv_id}/cancel")
async def cancel_run(conv_id: int, request: Request):
    """Stop the run for this conversation. Anything already generated is kept."""
    return {"cancelled": request.app.state.runs.cancel(conv_id)}


@router.post("/{conv_id}/stream")
async def stream_message(conv_id: int, body: ChatRequest, request: Request):
    settings = request.app.state.settings
    provider = request.app.state.provider
    runs: RunManager = request.app.state.runs
    model = body.model or settings.default_model

    parallel = request.app.state.permissions.allow_parallel_chats
    busy = runs.blocking(conv_id, parallel)  # checked first so a refused request leaves no orphan message behind
    if busy:
        with session_scope() as db:
            other = db.get(Conversation, busy.conv_id)
            raise _busy_error(other.title if other else None)

    upload_store = request.app.state.upload_store
    atts: list[dict] = []
    if body.attachments:
        require(request, "allow_file_attachments", "Attaching files")
        for upload_id in body.attachments:
            try:
                atts.append(upload_store.get(upload_id))
            except UploadError:
                raise HTTPException(422, "An attached file no longer exists. Attach it again.")

    prev: list[tuple[str, str]] = []
    with session_scope() as db:
        conv = _get_or_404(db, conv_id)
        user_msg = Message(conversation_id=conv_id, role="user", content=body.content)
        db.add(user_msg)
        db.flush()
        user_msg_id = user_msg.id
        for a in atts:
            db.add(MessageAttachment(conversation_id=conv_id, message_id=user_msg_id, upload_id=a["id"], name=a["name"][:120], kind=a["kind"], size=a["size"]))
        if not atts:
            rows = db.scalars(select(MessageAttachment).where(MessageAttachment.conversation_id == conv_id).order_by(MessageAttachment.id.desc()).limit(8)).all()
            prev = [(r.upload_id, r.name) for r in rows]
        if conv.title == "New chat":
            conv.title = make_title(body.content)
        title = conv.title
        history = [(m.role, m.content) for m in conv.messages]

    perms = request.app.state.permissions
    project_store = request.app.state.project_store
    system_prompt = SYSTEM_PROMPT
    turn_notes: list[str] = []
    decision = memory_decide(body.content)
    if perms.allow_memory:
        saved_note = False
        with session_scope() as db:
            notes = [m.text for m in db.scalars(select(Memory).order_by(Memory.id)).all()]
            if decision.kind == "save":
                if len(notes) >= MAX_NOTES:
                    turn_notes.append(f"Memory is full ({MAX_NOTES} notes), so this was NOT saved. Tell the user to delete a note in Settings.")
                else:
                    db.add(Memory(text=decision.text, source="user"))
                    notes.append(decision.text)
                    saved_note = True
                    turn_notes.append(f"Saved to memory: \"{decision.text}\". Confirm this briefly.")
            elif decision.kind == "refuse":
                turn_notes.append(f"NOT saved to memory because {decision.reason}. Tell the user ForgeAI does not keep secrets in memory.")
        if saved_note:
            request.app.state.audit.record("memory_saved", source="chat")
        system_prompt += memory_block(notes)
    elif decision.kind != "none":
        turn_notes.append("Memory is turned off in Settings (Permissions), so nothing was saved. Tell the user how to turn it on.")
    for pname in mentioned_projects(body.content, [m["name"] for m in project_store.list()]):
        try:
            turn_notes.append(describe_project(project_store.manifest(pname)))
        except (OSError, ValueError):
            pass
    # Files: attached now, or attached earlier and referred to again ("what does page 2 say?").
    if not atts and prev and perms.allow_file_attachments and needs_previous(body.content, [n for _, n in prev]):
        for upload_id in list(dict.fromkeys(i for i, _ in prev))[:2]:
            try:
                atts.append(upload_store.get(upload_id))
            except UploadError:
                continue   # deleted since
        if atts:
            turn_notes.append("Files attached earlier in this conversation are included again below because the message refers to a file.")
    attachments_text, images_b64 = "", []
    if atts:
        vision = await provider.supports_vision(model) if any(a["kind"] == "image" for a in atts) else False
        attachments_text, image_atts = build_attachment_context(atts, int(settings.context_tokens * CHARS_PER_TOKEN * 0.5), vision)
        for a in image_atts:
            res = await asyncio.to_thread(extract, upload_store.path_of(a), kind="image", want_image=True)
            if res.ok and res.image_b64:
                images_b64.append(res.image_b64)
    disabled: dict[str, str] = {}
    if not perms.allow_tool_creation:
        disabled["build_tool"] = "Creating tools is turned off in Settings (Permissions)."
    if not perms.allow_project_generation:
        disabled["build_app"] = "Creating projects is turned off in Settings (Permissions)."
        disabled["modify_project"] = "Creating and changing projects is turned off in Settings (Permissions)."
    if not perms.allow_workspace_changes:
        disabled["create_file"] = "Workspace file proposals are turned off in Settings (Permissions)."
        disabled["repair_code"] = "Workspace file proposals are turned off in Settings (Permissions)."
    if not perms.allow_program_runs or not perms.allow_approved_python_runs:
        disabled["execute_code"] = "Approved Python execution is turned off in Settings (Permissions)."

    def save(text: str) -> int | None:
        if not text.strip():
            return None
        with session_scope() as db:
            msg = Message(conversation_id=conv_id, role="assistant", content=text)
            db.add(msg)
            db.flush()
            return msg.id

    def on_run(state: RunState) -> None:
        try:
            with session_scope() as db:
                db.add(AgentRun(conversation_id=conv_id, user_message_id=user_msg_id, intent=state.intent,
                                goal=state.goal[:300], status=state.status, planner=state.planner, note=state.note,
                                steps_json=json.dumps(state.public()["steps"])))
        except Exception:
            log.exception("could not store agent run")

    tool_store = request.app.state.tool_store
    factory = ToolFactory(provider, model, tool_store, set(get_registry()), options={"num_ctx": settings.context_tokens},
                          gen_timeout=settings.tool_gen_timeout_s, test_timeout=settings.tool_run_timeout_s)
    project_factory = ProjectFactory(provider, model, request.app.state.project_store, options={"num_ctx": settings.context_tokens},
                                     gen_timeout=settings.project_gen_timeout_s, test_timeout=settings.project_test_timeout_s)
    focus = resolve_focus_project(body.content, [c for _, c in history[:-1]], project_store.list())
    modify_factory = (lambda req, out: project_factory.modify(focus, req, out)) if focus else None
    async def propose_workspace_file(user_request: str):
        require(request, "allow_workspace_changes", "Workspace changes")
        schema = {
            "type": "object",
            "properties": {
                "path": {"type": "string", "minLength": 1, "maxLength": 260},
                "content": {"type": "string", "maxLength": 262144},
                "summary": {"type": "string", "maxLength": 300},
            },
            "required": ["path", "content", "summary"],
        }
        messages = [
            {"role": "system", "content": (
                "You generate exactly one workspace file proposal for ForgeAI. Return valid JSON matching the schema. "
                "Use a simple relative path with a suitable filename and extension. Never use absolute paths, '..', "
                "drive letters, or paths outside the workspace. Generate complete, useful file contents. "
                "Do not claim to create, save, run, or test the file. Do not include markdown fences in content. "
                "If the user did not specify a filename, choose a clear descriptive filename."
            )},
            {"role": "user", "content": user_request[:8000]},
        ]
        raw = await provider.complete_json(model, messages, schema, **{"num_predict": 6000, "num_ctx": settings.context_tokens})
        try:
            import json as _json
            payload = _json.loads(raw)
        except Exception as exc:
            raise ValueError("The model did not return valid file proposal JSON") from exc
        if not isinstance(payload, dict) or not isinstance(payload.get("path"), str) or not isinstance(payload.get("content"), str):
            raise ValueError("The model response is missing a file path or file content")
        if not payload["path"].strip() or not payload["content"].strip():
            raise ValueError("The generated file path and content must not be empty")
        result = propose_change(ProposalBody(path=payload["path"], content=payload["content"], operation="create"), request)
        result["generation_summary"] = str(payload.get("summary") or "File proposal generated")[:300]
        return result

    async def propose_workspace_execution(user_request: str):
        require(request, "allow_program_runs", "Program execution")
        require(request, "allow_approved_python_runs", "Approved Python execution")
        paths = named_paths(user_request)
        py_paths = [p for p in paths if p.lower().endswith(".py")]
        if len(py_paths) != 1:
            raise ValueError("Please name exactly one existing .py file in the workspace.")
        # This creates a pending request only. The separate approve endpoint performs execution.
        return propose_execution(ExecutionBody(path=py_paths[0], argv=[]), request)

    def _debug_evidence(user_request: str) -> dict:
        paths = [p for p in named_paths(user_request) if p.lower().endswith(".py")]
        if len(paths) != 1:
            raise ValueError("Please name exactly one .py file in the workspace.")
        rel = paths[0]
        target = safe_join(settings.workspace_dir, rel)
        if target.is_symlink() or not target.is_file():
            raise ValueError("The named Python file does not exist as a regular workspace file.")

        # Never silently truncate source before asking the model for a complete-file replacement.
        source_bytes = target.read_bytes()
        source_hash = hashlib.sha256(source_bytes).hexdigest()
        if len(source_bytes) > 65536:
            raise ValueError(
                "This Python file is larger than the 64 KiB autonomous-debugging limit. "
                "No repair was generated because the model must receive the complete source file."
            )
        try:
            source = source_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ValueError("The Python file is not valid UTF-8; repair generation was stopped to avoid changing its encoding.") from exc

        records_dir = settings.data_dir / "workspace_executions"
        latest = None
        if records_dir.is_dir():
            for record_path in sorted(records_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
                try:
                    record = json.loads(record_path.read_text(encoding="utf-8"))
                except (OSError, json.JSONDecodeError):
                    continue
                if record.get("path") == rel.replace("\\", "/") and record.get("status") == "completed":
                    latest = {k: record.get(k) for k in ("id", "path", "status", "file_sha256", "result", "finished_at")}
                    latest["matches_current_source"] = record.get("file_sha256") == source_hash
                    break
        return {"path": rel, "source": source, "source_sha256": source_hash,
                "latest_execution": latest}

    async def debug_workspace_file(user_request: str):
        return _debug_evidence(user_request)

    async def propose_repaired_file(user_request: str):
        require(request, "allow_workspace_changes", "Workspace changes")
        evidence = _debug_evidence(user_request)
        if not evidence.get("latest_execution"):
            raise ValueError("No completed execution result exists for this file. Run it through the approved execution workflow first.")
        if not evidence["latest_execution"].get("matches_current_source"):
            raise ValueError("The file has changed since its latest completed execution. Run the current file through the approved execution workflow before requesting a repair.")
        schema = {"type": "object", "properties": {
            "path": {"type": "string", "minLength": 1, "maxLength": 260},
            "content": {"type": "string", "maxLength": 262144},
            "summary": {"type": "string", "maxLength": 300}}, "required": ["path", "content", "summary"]}
        messages = [
            {"role": "system", "content": (
                "You are ForgeAI's code repair generator. Return only valid JSON matching the schema. "
                "Use the exact existing path. Repair the actual defect shown by the source and real execution result. "
                "Preserve intended behavior and existing useful tests. Do not remove deliberate failure behavior unless "
                "the user explicitly asks to make the program succeed. Do not claim the code was applied or tested. "
                "Return the complete corrected file, without markdown fences. If evidence is insufficient, explain this in summary and preserve content unchanged.")},
            {"role": "user", "content": "User request:\n" + user_request[:4000] + "\n\nExisting source and actual execution evidence:\n" + json.dumps(evidence, ensure_ascii=False)[:90000]},
        ]
        raw = await provider.complete_json(model, messages, schema, **{"num_predict": 6000, "num_ctx": settings.context_tokens})
        try:
            payload = json.loads(raw)
        except Exception as exc:
            raise ValueError("The model did not return valid replacement JSON") from exc
        if not isinstance(payload, dict) or payload.get("path") != evidence["path"] or not isinstance(payload.get("content"), str):
            raise ValueError("The generated replacement must use the exact existing path and include full content")
        if not payload["content"].strip():
            raise ValueError("The generated replacement content is empty")
        if payload["content"] == evidence["source"]:
            raise ValueError("The model did not produce a change. No replacement proposal was created because the generated content is identical to the current file.")
        if len(payload["content"].encode("utf-8")) > 256 * 1024:
            raise ValueError("The generated replacement exceeds the 256 KiB workspace proposal limit.")
        result = propose_change(ProposalBody(path=evidence["path"], content=payload["content"],
                                             operation="replace", expected_sha256=evidence["source_sha256"]), request)
        result["generation_summary"] = str(payload.get("summary") or "Corrected replacement generated")[:300]
        return result

    gen = run_agent_turn(
        provider=provider, model=model, user_text=body.content, history=history, system_prompt=system_prompt,
        tool_factory=factory.run, project_factory=project_factory.run, modify_factory=modify_factory, proposal_factory=propose_workspace_file if perms.allow_workspace_changes else None,
        execution_factory=propose_workspace_execution if perms.allow_program_runs and perms.allow_approved_python_runs else None,
        debug_factory=debug_workspace_file, repair_factory=propose_repaired_file if perms.allow_workspace_changes else None,
        focus_project=focus, disabled=disabled, turn_notes=turn_notes,
        attachments_text=attachments_text, images=images_b64 or None,
        workspace=settings.workspace_dir,
        registry=build_registry(tool_store, settings.tool_run_timeout_s, include_user_tools=perms.allow_program_runs),
        options={"num_ctx": settings.context_tokens},
        context_tokens=settings.context_tokens, think=body.think, save=save, on_run=on_run,
        meta={"title": title, "model": model}, tool_timeout=settings.tool_timeout_s)
    try:
        handle = runs.start(conv_id, lambda: gen, parallel=parallel)  # runs in the background: survives navigation, reloads and closed tabs
    except RunBusy:
        raise _busy_error(None)
    return StreamingResponse(runs.subscribe(handle), media_type="text/event-stream", headers=SSE_HEADERS)
