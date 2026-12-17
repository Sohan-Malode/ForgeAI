"""Settings, permissions, memory notes, storage and the audit log."""
import json
from dataclasses import asdict
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select

from ..db.database import session_scope
from ..db.models import AppSetting, Conversation, Memory
from ..services.appsettings import (EDITABLE, FIELDS, PERMISSION_FIELDS, PERMISSION_KEYS, Permissions, apply_settings,
                                    validate_update)
from ..services.memory import MAX_NOTES, clean_note, looks_secret
from ..services.storage import dir_size
from .guards import audit

router = APIRouter(prefix="/api", tags=["settings"])
KEY = "overrides"


def _load() -> dict:
    with session_scope() as db:
        row = db.get(AppSetting, KEY)
        try:
            return json.loads(row.value) if row else {}
        except ValueError:
            return {}


def _save(data: dict) -> None:
    with session_scope() as db:
        row = db.get(AppSetting, KEY)
        if row:
            row.value = json.dumps(data)
        else:
            db.add(AppSetting(key=KEY, value=json.dumps(data)))


def apply_runtime(app, data: dict) -> None:
    """Make saved overrides take effect immediately (no restart needed)."""
    perms = Permissions(**{k: v for k, v in data.get("permissions", {}).items() if k in PERMISSION_KEYS and isinstance(v, bool)})
    values = {k: v for k, v in data.get("values", {}).items() if k in EDITABLE}
    app.state.permissions = perms
    app.state.settings = apply_settings(app.state.base_settings, values)
    prov = app.state.provider
    new_url = app.state.settings.ollama_url.rstrip("/")
    if prov.base_url != new_url:
        prov.base_url = new_url
        prov.clear_caches()


def load_runtime(app) -> None:
    apply_runtime(app, _load())


def _payload(app) -> dict:
    s, base, p = app.state.settings, app.state.base_settings, app.state.permissions
    return {
        "fields": [{**f, "value": getattr(s, f["key"]), "default": getattr(base, f["key"])} for f in FIELDS],
        "permissions": [{**f, "value": getattr(p, f["key"]), "default": getattr(Permissions(), f["key"])} for f in PERMISSION_FIELDS],
        "readonly": {"host": s.host, "port": s.port, "workspace": str(s.workspace_dir), "data": str(s.data_dir)},
    }


@router.get("/settings")
def get_settings(request: Request):
    return _payload(request.app)


class SettingsUpdate(BaseModel):
    values: dict[str, Any] = Field(default_factory=dict)
    permissions: dict[str, Any] = Field(default_factory=dict)


@router.put("/settings")
def update_settings(body: SettingsUpdate, request: Request):
    app = request.app
    data = _load()
    cur_perms = {**asdict(Permissions()), **data.get("permissions", {})}
    clean_v, clean_p, errs = validate_update(body.values, body.permissions, cur_perms["allow_remote_ollama"])
    if errs:
        raise HTTPException(422, "; ".join(errs))
    values = dict(data.get("values", {}))
    for k, v in clean_v.items():
        values.pop(k, None) if v is None else values.__setitem__(k, v)
    perms = {**data.get("permissions", {}), **clean_p}
    # Turning remote access off must not leave a remote address active.
    effective_url = values.get("ollama_url", app.state.base_settings.ollama_url)
    _, _, url_errs = validate_update({"ollama_url": effective_url}, {}, bool(perms.get("allow_remote_ollama", False)))
    if url_errs:
        raise HTTPException(422, "Change the Ollama address back to this computer first. " + url_errs[0])
    new = {"values": values, "permissions": perms}
    _save(new)
    apply_runtime(app, new)
    audit(request, "settings_changed", changed=", ".join(sorted([*clean_v, *clean_p])))
    return _payload(app)


# ---- memory notes
class NoteIn(BaseModel):
    text: str = Field(min_length=3, max_length=400)


def _note_out(m: Memory) -> dict:
    return {"id": m.id, "text": m.text, "source": m.source, "created_at": m.created_at.isoformat()}


@router.get("/memory")
def list_memory():
    with session_scope() as db:
        return [_note_out(m) for m in db.scalars(select(Memory).order_by(Memory.id)).all()]


@router.post("/memory", status_code=201)
def add_memory(body: NoteIn, request: Request):
    if not request.app.state.permissions.allow_memory:
        raise HTTPException(403, "Memory is turned off in Settings (Permissions).")
    text = clean_note(body.text)
    if looks_secret(text):
        raise HTTPException(422, "That looks like a password, key or other secret. ForgeAI does not keep secrets in memory.")
    with session_scope() as db:
        if (db.scalar(select(func.count()).select_from(Memory)) or 0) >= MAX_NOTES:
            raise HTTPException(409, f"Memory holds at most {MAX_NOTES} notes. Delete one first.")
        m = Memory(text=text, source="user")
        db.add(m)
        db.flush()
        out = _note_out(m)
    audit(request, "memory_saved", source="settings")
    return out


@router.delete("/memory/{note_id}", status_code=204)
def delete_memory(note_id: int, request: Request):
    with session_scope() as db:
        m = db.get(Memory, note_id)
        if m is None:
            raise HTTPException(404, "Note not found")
        db.delete(m)
    audit(request, "memory_deleted")


@router.delete("/memory", status_code=204)
def clear_memory(request: Request, confirm: bool = Query(default=False)):
    if not confirm:
        raise HTTPException(400, "Add ?confirm=true to clear all memory notes")
    with session_scope() as db:
        db.execute(delete(Memory))
    audit(request, "memory_cleared")


# ---- storage
@router.get("/storage")
def storage(request: Request):
    s = request.app.state.settings
    items = [
        ("Conversations and settings (database)", s.data_dir / "forgeai.db"),
        ("Tools (code, tests, history)", s.data_dir / "tools"),
        ("Project records (history)", s.data_dir / "projects"),
        ("Uploaded files", s.workspace_dir / "uploads"),
        ("Workspace (your files and generated projects)", s.workspace_dir),
        ("Audit log", s.data_dir / "audit.jsonl"),
    ]
    rows = [{"label": label, "path": str(p), "bytes": dir_size(p)} for label, p in items]
    return {"items": rows, "total": sum(r["bytes"] for r in rows)}


class Confirm(BaseModel):
    confirm: bool = False


@router.post("/storage/clear-conversations")
def clear_conversations(body: Confirm, request: Request):
    if not body.confirm:
        raise HTTPException(400, "Confirmation required")
    if request.app.state.runs.active() is not None:
        raise HTTPException(409, "ForgeAI is working on a request. Stop it first.")
    with session_scope() as db:
        convs = db.scalars(select(Conversation)).all()
        n = len(convs)
        for c in convs:
            db.delete(c)  # cascades to messages and run records
    audit(request, "conversations_cleared", count=n)
    return {"deleted": n}


@router.post("/storage/clear-uploads")
def clear_uploads(body: Confirm, request: Request):
    if not body.confirm:
        raise HTTPException(400, "Confirmation required")
    n = request.app.state.upload_store.clear()
    audit(request, "uploads_cleared", count=n)
    return {"deleted": n}


# ---- audit log
@router.get("/audit")
def get_audit(request: Request, limit: int = Query(default=100, ge=1, le=500)):
    return request.app.state.audit.recent(limit)


@router.post("/audit/clear")
def clear_audit(body: Confirm, request: Request):
    if not body.confirm:
        raise HTTPException(400, "Confirmation required")
    request.app.state.audit.clear()
    audit(request, "audit_cleared")
    return {"cleared": True}
