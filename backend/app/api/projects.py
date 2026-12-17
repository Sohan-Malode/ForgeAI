"""Project library API: list, inspect, test, run, download, preview and delete generated projects."""
from fastapi import APIRouter, HTTPException, Query, Request, Response
from pydantic import BaseModel, Field

from ..core.security import SecurityError, safe_join
from ..projects.preview import PREVIEW_EXT, inject_shim, mime_for, preview_headers, zip_project
from ..projects.runner import run_python
from ..projects.store import ProjectStore
from ..projects.testing import run_project_tests
from .guards import audit, require

router = APIRouter(prefix="/api/projects", tags=["projects"])


def _store(request: Request) -> ProjectStore:
    return request.app.state.project_store


def _manifest(store: ProjectStore, name: str) -> dict:
    if not store.exists(name):
        raise HTTPException(404, "Project not found")
    return store.manifest(name)


@router.get("")
def list_projects(request: Request):
    return _store(request).list()


@router.get("/{name}")
def get_project(name: str, request: Request):
    store = _store(request)
    _manifest(store, name)
    m = store.refresh_files(name)  # the folder is the truth: picks up files you edited or added yourself
    return {"manifest": m, "history": store.history(name)}


@router.get("/{name}/file")
def get_file(name: str, request: Request, path: str = Query(max_length=200)):
    store = _store(request)
    _manifest(store, name)
    try:
        content, truncated = store.read_file(name, path)
    except SecurityError as e:
        raise HTTPException(400, str(e))
    except FileNotFoundError:
        raise HTTPException(404, "File not found")
    except ValueError:
        raise HTTPException(415, "This looks like a binary file")
    return {"path": path, "content": content, "truncated": truncated}


@router.post("/{name}/test")
def test_project(name: str, request: Request):
    require(request, "allow_program_runs", "Running generated code")
    store = _store(request)
    _manifest(store, name)
    return run_project_tests(store, name, timeout=request.app.state.settings.project_test_timeout_s)


class RunBody(BaseModel):
    args: list[str] = Field(default_factory=list, max_length=10)
    stdin: str = Field(default="", max_length=10_000)


@router.post("/{name}/run")
def run_project(name: str, body: RunBody, request: Request):
    require(request, "allow_program_runs", "Running generated code")
    store = _store(request)
    m = _manifest(store, name)
    if m["kind"] != "python" or not m.get("entry"):
        raise HTTPException(409, "Only Python projects can be run here; web projects open in the preview")
    if any(len(a) > 200 for a in body.args):
        raise HTTPException(422, "Arguments are limited to 200 characters each")
    r = run_python(store.project_dir(name), mode="script", target=m["entry"], argv=body.args, stdin=body.stdin,
                   timeout=request.app.state.settings.project_run_timeout_s)
    store.add_history(name, {"kind": "run", "ok": r.ok, "summary": f"exit code {r.exit_code}" + (" (timed out)" if r.timed_out else ""),
                             "details": {"args": body.args, "output": r.output[-2000:]}})
    audit(request, "project_run", project=name, ok=r.ok)
    return {"ok": r.ok, "exit_code": r.exit_code, "output": r.output, "timed_out": r.timed_out, "duration_ms": r.duration_ms}


@router.get("/{name}/zip")
def download_zip(name: str, request: Request):
    store = _store(request)
    _manifest(store, name)
    try:
        data = zip_project(store.project_dir(name))
    except ValueError as e:
        raise HTTPException(413, str(e))
    return Response(data, media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{name}.zip"'})


@router.get("/{name}/preview/{path:path}")
def preview(name: str, path: str, request: Request):
    store = _store(request)
    m = _manifest(store, name)
    if m["kind"] != "web":
        raise HTTPException(409, "Only web projects have a preview")
    rel = path or "index.html"
    try:
        target = safe_join(store.project_dir(name), rel)
    except SecurityError:
        raise HTTPException(404, "Not found")
    if not target.is_file() or target.suffix.lower() not in PREVIEW_EXT:
        raise HTTPException(404, "Not found")
    data = target.read_bytes()
    if target.suffix.lower() == ".html":
        data = inject_shim(data.decode("utf-8", errors="replace")).encode("utf-8")
    return Response(data, media_type=mime_for(rel).split(";")[0], headers={**preview_headers(), "Content-Type": mime_for(rel)})


@router.delete("/{name}", status_code=204)
def delete_project(name: str, request: Request):
    store = _store(request)
    _manifest(store, name)
    store.delete(name)
    audit(request, "project_deleted", project=name)
