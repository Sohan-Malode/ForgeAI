"""Read-only view of the workspace folder for the UI (same sandbox rules as the agent tools)."""
from fastapi import APIRouter, HTTPException, Query, Request
from ..agent.tools import list_entries
from ..core.security import SecurityError

router = APIRouter(prefix="/api/workspace", tags=["workspace"])


@router.get("/files")
def workspace_files(request: Request, path: str = Query(default=".", max_length=260)):
    root = request.app.state.settings.workspace_dir
    try:
        return {"path": path, "root": str(root), "entries": list_entries(root, path)}
    except SecurityError as e:
        raise HTTPException(400, str(e))
    except (FileNotFoundError, NotADirectoryError):
        raise HTTPException(404, "Folder not found")
