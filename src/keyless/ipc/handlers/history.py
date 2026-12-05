"""History resource handlers."""

from __future__ import annotations

from keyless.ipc.http import Request


def get_history(request: Request) -> dict[str, object]:
    raw = request.query.get("limit", "50")
    try:
        limit = max(1, min(200, int(raw)))
    except ValueError:
        limit = 50
    return {"actions": request.server.history.recent(limit)}


def clear_history(request: Request) -> dict[str, object]:
    request.server.history.clear()
    return {"ok": True, "actions": []}
