"""Read-only agent introspection endpoints (handy for the Tools page and for debugging)."""
from fastapi import APIRouter, Query
from ..agent.intent import classify_intent
from ..agent.tools import get_registry

router = APIRouter(prefix="/api/agent", tags=["agent"])


@router.get("/tools")
def list_tools():
    return [{"name": t.name, "description": t.description, "risk": t.risk, "params": t.params}
            for t in get_registry().values()]


@router.get("/classify")
def classify(text: str = Query(min_length=1, max_length=2000)):
    r = classify_intent(text)
    return {"intent": r.intent, "needs_planning": r.needs_planning, "reasons": r.reasons}
