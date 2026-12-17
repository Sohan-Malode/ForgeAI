"""Shared permission checks and audit helpers for the API layer."""
from fastapi import HTTPException, Request


def require(request: Request, flag: str, what: str) -> None:
    if not getattr(request.app.state.permissions, flag):
        raise HTTPException(403, f"{what} is turned off in Settings (Permissions).")


def audit(request: Request, event: str, **details) -> None:
    request.app.state.audit.record(event, **details)
