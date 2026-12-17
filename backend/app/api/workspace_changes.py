"""Two-phase workspace file changes: propose first, explicitly approve to apply."""
from __future__ import annotations
import hashlib
import json
import secrets
import time
from pathlib import Path
from threading import RLock
from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from ..core.security import SecurityError, safe_join
from .guards import audit, require

router = APIRouter(prefix="/api/workspace/changes", tags=["workspace changes"])
_lock = RLock()
MAX_CONTENT_BYTES = 256 * 1024
MAX_PENDING = 100


class ProposalBody(BaseModel):
    path: str = Field(min_length=1, max_length=260)
    content: str = Field(max_length=MAX_CONTENT_BYTES)
    operation: Literal["create", "replace"] = "create"
    expected_sha256: str | None = Field(default=None, max_length=64)


def _store(request: Request) -> Path:
    root = request.app.state.settings.data_dir / "workspace_changes"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _proposal_path(store: Path, proposal_id: str) -> Path:
    if len(proposal_id) != 32 or any(c not in "0123456789abcdef" for c in proposal_id):
        raise HTTPException(404, "Proposal not found")
    return store / f"{proposal_id}.json"


def _load(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise HTTPException(404, "Proposal not found")
    except (OSError, json.JSONDecodeError):
        raise HTTPException(500, "Could not read proposal")


@router.post("", status_code=201)
def propose_change(body: ProposalBody, request: Request):
    require(request, "allow_workspace_changes", "Workspace changes")
    workspace = request.app.state.settings.workspace_dir
    try:
        target = safe_join(workspace, body.path)
    except SecurityError as exc:
        raise HTTPException(400, str(exc))
    if target.is_symlink() or (target.exists() and not target.is_file()):
        raise HTTPException(400, "Target must be a regular file, not a symlink or directory")
    content_bytes = body.content.encode("utf-8")
    if len(content_bytes) > MAX_CONTENT_BYTES:
        raise HTTPException(413, "File content exceeds the 256 KB limit")
    current_hash = hashlib.sha256(target.read_bytes()).hexdigest() if target.exists() else None
    if body.operation == "create":
        if current_hash is not None:
            raise HTTPException(409, "File already exists. Use replace with its current SHA-256 to request an overwrite.")
        if body.expected_sha256 is not None:
            raise HTTPException(422, "expected_sha256 is only valid for replace")
    else:
        if current_hash is None:
            raise HTTPException(404, "Cannot replace a file that does not exist")
        # SHA-256 hex digests are case-insensitive. Normalize user input because
        # PowerShell commonly prints uppercase while hashlib.hexdigest() is lowercase.
        supplied_hash = body.expected_sha256.strip().lower() if body.expected_sha256 else None
        if not supplied_hash or supplied_hash != current_hash:
            raise HTTPException(409, "Replacement requires the file's current SHA-256 to prevent stale edits")
    store = _store(request)
    with _lock:
        pending = [p for p in store.glob("*.json") if _load(p).get("status") == "pending"]
        if len(pending) >= MAX_PENDING:
            raise HTTPException(429, "Too many saved proposals. Approve or reject pending proposals first.")
        proposal_id = secrets.token_hex(16)
        record = {
            "id": proposal_id, "path": body.path.replace("\\\\", "/"),
            "operation": body.operation, "content": body.content,
            "expected_sha256": current_hash, "content_sha256": hashlib.sha256(content_bytes).hexdigest(),
            "status": "pending", "created_at": time.time(),
        }
        _proposal_path(store, proposal_id).write_text(json.dumps(record), encoding="utf-8")
    audit(request, "workspace_change_proposed", path=record["path"], operation=record["operation"])
    return {k: v for k, v in record.items() if k != "content"} | {"content_preview": body.content[:2000]}


@router.get("")
def list_proposals(request: Request):
    store = _store(request)
    out = []
    with _lock:
        for path in sorted(store.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                r = _load(path)
                out.append({k: v for k, v in r.items() if k != "content"} |
                           {"content_preview": r["content"][:2000]})
            except HTTPException:
                continue
    return {"proposals": out}


@router.post("/{proposal_id}/approve")
def approve_proposal(proposal_id: str, request: Request):
    require(request, "allow_workspace_changes", "Workspace changes")
    store = _store(request)
    path = _proposal_path(store, proposal_id)
    with _lock:
        record = _load(path)
        if record["status"] != "pending":
            raise HTTPException(409, f"Proposal is already {record['status']}")
        workspace = request.app.state.settings.workspace_dir
        try:
            target = safe_join(workspace, record["path"])
        except SecurityError as exc:
            raise HTTPException(400, str(exc))
        if target.is_symlink() or (target.exists() and not target.is_file()):
            raise HTTPException(400, "Target is no longer a regular file")
        now_hash = hashlib.sha256(target.read_bytes()).hexdigest() if target.exists() else None
        if now_hash != record["expected_sha256"]:
            raise HTTPException(409, "Workspace file changed since proposal. Reject this proposal and create a new one.")
        if record["operation"] == "create" and target.exists():
            raise HTTPException(409, "File already exists")
        if record["operation"] == "replace" and not target.exists():
            raise HTTPException(409, "File no longer exists")
        data = record["content"].encode("utf-8")
        if hashlib.sha256(data).hexdigest() != record["content_sha256"]:
            raise HTTPException(409, "Proposal content integrity check failed")
        target.parent.mkdir(parents=True, exist_ok=True)
        temp = target.with_name(target.name + f".forgeai-{proposal_id}.tmp")
        try:
            temp.write_bytes(data)
            temp.replace(target)
        finally:
            try:
                temp.unlink(missing_ok=True)
            except OSError:
                pass
        record["status"] = "approved"
        record["approved_at"] = time.time()
        path.write_text(json.dumps(record), encoding="utf-8")
    audit(request, "workspace_change_approved", path=record["path"], operation=record["operation"])
    return {"ok": True, "path": record["path"], "sha256": record["content_sha256"], "bytes": len(data)}


@router.post("/{proposal_id}/reject")
def reject_proposal(proposal_id: str, request: Request):
    require(request, "allow_workspace_changes", "Workspace changes")
    store = _store(request)
    path = _proposal_path(store, proposal_id)
    with _lock:
        record = _load(path)
        if record["status"] != "pending":
            raise HTTPException(409, f"Proposal is already {record['status']}")
        record["status"] = "rejected"
        record["rejected_at"] = time.time()
        path.write_text(json.dumps(record), encoding="utf-8")
    audit(request, "workspace_change_rejected", path=record["path"])
    return {"ok": True, "status": "rejected"}
