"""Uploading, listing and deleting attached files. Files are parsed in an isolated process (see files/worker.py)."""
from fastapi import APIRouter, HTTPException, Request, UploadFile

from ..files.extract import extract, kind_of, sniff, supported_extensions
from ..files.store import UploadError
from .guards import audit, require

router = APIRouter(prefix="/api/files", tags=["files"])


def _public(m: dict, preview: bool = False) -> dict:
    out = {k: m.get(k) for k in ("id", "name", "kind", "size", "summary", "truncated", "created_at")}
    out["chars"] = len(m.get("text", ""))
    if preview:
        out["preview"] = m.get("text", "")[:3000]
    return out


@router.post("", status_code=201)
def upload(file: UploadFile, request: Request):
    require(request, "allow_file_attachments", "Attaching files")
    store = request.app.state.upload_store
    original = file.filename or "file"
    kind = kind_of(original)
    if kind is None:
        raise HTTPException(415, "That file type is not supported. Supported: " + ", ".join(supported_extensions()))
    try:
        upload_id, path, size, sha = store.save_stream(original, iter(lambda: file.file.read(1 << 20), b""))
    except UploadError as e:
        raise HTTPException(e.status, str(e))
    if size == 0:
        store.discard(upload_id, path)
        raise HTTPException(422, "The file is empty")
    if not sniff(path, kind):   # the content must match what the extension claims
        store.discard(upload_id, path)
        raise HTTPException(415, f"That does not look like a real {kind} file")
    res = extract(path, kind=kind)
    if not res.ok:
        store.discard(upload_id, path)
        raise HTTPException(422, f"The file could not be read: {res.error}")
    meta = store.finalize(upload_id, {"name": path.name.split("-", 1)[1], "stored": path.name, "kind": kind, "size": size, "sha256": sha,
                                      "summary": res.summary, "text": res.text, "truncated": res.truncated, "meta": res.meta})
    audit(request, "file_uploaded", name=meta["name"], kind=kind, bytes=size)
    return _public(meta)


@router.get("")
def list_files(request: Request):
    return [_public(m) for m in request.app.state.upload_store.list()]


@router.get("/{upload_id}")
def get_file(upload_id: str, request: Request):
    try:
        return _public(request.app.state.upload_store.get(upload_id), preview=True)
    except UploadError as e:
        raise HTTPException(e.status, str(e))


@router.delete("/{upload_id}", status_code=204)
def delete_file(upload_id: str, request: Request):
    try:
        request.app.state.upload_store.delete(upload_id)
    except UploadError as e:
        raise HTTPException(e.status, str(e))
    audit(request, "file_deleted")
