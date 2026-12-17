"""Two-step approval and execution of one Python file in the workspace."""
from __future__ import annotations
import hashlib, json, secrets, time
from pathlib import Path
from threading import RLock
from typing import Any
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from ..core.security import SecurityError, safe_join
from ..projects.workspace_runner import run_workspace_script
from .guards import audit, require

router = APIRouter(prefix='/api/workspace/executions', tags=['workspace executions'])
_lock = RLock()
MAX_PENDING = 50

class ExecutionBody(BaseModel):
    path: str = Field(min_length=1, max_length=260)
    argv: list[str] = Field(default_factory=list, max_length=20)


def _store(request: Request) -> Path:
    path = request.app.state.settings.data_dir / 'workspace_executions'
    path.mkdir(parents=True, exist_ok=True)
    return path


def _record_path(store: Path, execution_id: str) -> Path:
    if len(execution_id) != 32 or any(c not in '0123456789abcdef' for c in execution_id):
        raise HTTPException(404, 'Execution request not found')
    return store / f'{execution_id}.json'


def _load(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except FileNotFoundError:
        raise HTTPException(404, 'Execution request not found')
    except (OSError, json.JSONDecodeError):
        raise HTTPException(500, 'Could not read execution request')


def _contains_symlink(root: Path, relative: str) -> bool:
    current = root
    for part in Path(relative.replace('\\', '/')).parts:
        if part in ('', '.'):
            continue
        current = current / part
        if current.is_symlink():
            return True
    return False


def _public(record: dict) -> dict:
    return {k: v for k, v in record.items() if k not in ('internal_error',)}


@router.post('', status_code=201)
def propose_execution(body: ExecutionBody, request: Request):
    require(request, 'allow_program_runs', 'Program execution')
    require(request, 'allow_approved_python_runs', 'Approved Python execution')
    if any(not isinstance(x, str) or len(x) > 500 or '\x00' in x for x in body.argv):
        raise HTTPException(422, 'Arguments must be plain strings of at most 500 characters')
    try:
        target = safe_join(request.app.state.settings.workspace_dir, body.path)
    except SecurityError as exc:
        raise HTTPException(400, str(exc))
    if _contains_symlink(request.app.state.settings.workspace_dir, body.path) or not target.is_file() or target.suffix.lower() != '.py':
        raise HTTPException(400, 'Target must be an existing regular .py file inside the workspace')
    store = _store(request)
    with _lock:
        pending = [p for p in store.glob('*.json') if _load(p).get('status') == 'pending']
        if len(pending) >= MAX_PENDING:
            raise HTTPException(429, 'Too many pending execution requests. Approve or reject some first.')
        execution_id = secrets.token_hex(16)
        file_hash = hashlib.sha256(target.read_bytes()).hexdigest()
        record = {'id': execution_id, 'path': body.path.replace('\\', '/'), 'argv': body.argv,
                  'file_sha256': file_hash, 'status': 'pending', 'created_at': time.time(), 'approved_at': None,
                  'finished_at': None, 'result': None}
        _record_path(store, execution_id).write_text(json.dumps(record), encoding='utf-8')
    audit(request, 'workspace_execution_proposed', path=record['path'])
    return _public(record)


@router.get('')
def list_executions(request: Request):
    store = _store(request)
    records = []
    with _lock:
        for p in sorted(store.glob('*.json'), key=lambda x: x.stat().st_mtime, reverse=True):
            try:
                records.append(_public(_load(p)))
            except HTTPException:
                continue
    return {'executions': records}


@router.post('/{execution_id}/approve')
def approve_execution(execution_id: str, request: Request):
    require(request, 'allow_program_runs', 'Program execution')
    require(request, 'allow_approved_python_runs', 'Approved Python execution')
    store = _store(request)
    path = _record_path(store, execution_id)
    with _lock:
        record = _load(path)
        if record['status'] != 'pending':
            raise HTTPException(409, f"Execution request is already {record['status']}")
        record['status'] = 'running'
        record['approved_at'] = time.time()
        path.write_text(json.dumps(record), encoding='utf-8')
    try:
        try:
            target = safe_join(request.app.state.settings.workspace_dir, record['path'])
        except SecurityError as exc:
            raise ValueError(str(exc))
        if _contains_symlink(request.app.state.settings.workspace_dir, record['path']) or not target.is_file() or target.suffix.lower() != '.py':
            raise ValueError('Execution target is no longer a regular Python file')
        if hashlib.sha256(target.read_bytes()).hexdigest() != record['file_sha256']:
            raise ValueError('Python file changed after the execution request. Create a new request for the updated file.')
        result = run_workspace_script(request.app.state.settings.workspace_dir, record['path'],
                                      record['argv'], min(request.app.state.settings.project_run_timeout_s, 30))
        payload = {'ok': result.ok, 'exit_code': result.exit_code, 'output': result.output,
                   'timed_out': result.timed_out, 'duration_ms': result.duration_ms}
    except Exception as exc:
        payload = {'ok': False, 'error': f'{type(exc).__name__}: {exc}'[:500]}
    with _lock:
        record = _load(path)
        record['status'] = 'completed'
        record['finished_at'] = time.time()
        record['result'] = payload
        path.write_text(json.dumps(record), encoding='utf-8')
    audit(request, 'workspace_execution_completed', path=record['path'], ok=bool(payload.get('ok')))
    return _public(record)


@router.post('/{execution_id}/reject')
def reject_execution(execution_id: str, request: Request):
    require(request, 'allow_program_runs', 'Program execution')
    require(request, 'allow_approved_python_runs', 'Approved Python execution')
    path = _record_path(_store(request), execution_id)
    with _lock:
        record = _load(path)
        if record['status'] != 'pending':
            raise HTTPException(409, f"Execution request is already {record['status']}")
        record['status'] = 'rejected'
        record['finished_at'] = time.time()
        path.write_text(json.dumps(record), encoding='utf-8')
    audit(request, 'workspace_execution_rejected', path=record['path'])
    return {'ok': True, 'status': 'rejected'}
