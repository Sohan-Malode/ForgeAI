"""Which agent run (if any) is in progress. The UI uses it to re-attach after a reload and to show activity."""
from datetime import datetime, timezone
from fastapi import APIRouter, Request

from ..db.database import session_scope
from ..db.models import Conversation

router = APIRouter(prefix="/api/runs", tags=["runs"])


@router.get("/active")
def active_run(request: Request):
    h = request.app.state.runs.active()
    if h is None:
        return None
    with session_scope() as db:
        conv = db.get(Conversation, h.conv_id)
        title = conv.title if conv else ""
    return {"conversation_id": h.conv_id, "title": title,
            "started_at": datetime.fromtimestamp(h.started_at, timezone.utc).isoformat(timespec="seconds")}


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).isoformat(timespec="seconds")


@router.get("")
def all_runs(request: Request):
    """Every run in progress (more than one only when 'Run several chats at once' is on) and whether that mode is on."""
    handles = request.app.state.runs.active_all()
    with session_scope() as db:
        titles = {h.conv_id: (db.get(Conversation, h.conv_id).title if db.get(Conversation, h.conv_id) else "") for h in handles}
    return {"parallel": request.app.state.permissions.allow_parallel_chats,
            "runs": [{"conversation_id": h.conv_id, "title": titles[h.conv_id], "started_at": _iso(h.started_at)} for h in handles]}
