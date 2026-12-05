"""Model resource handlers: pinned speech model status and download jobs."""

from __future__ import annotations

from keyless.ipc.http import Request
from keyless.ipc.outcomes import Outcome, tagged


def _model_state(model: dict[str, object]) -> Outcome:
    state = str(model.get("state", ""))
    if bool(model.get("ready")) or state == "ready":
        return Outcome.OK
    if state in ("downloading", "verifying"):
        return Outcome.DOWNLOADING
    return Outcome.MODEL_MISSING


def get_models(request: Request) -> dict[str, object]:
    model = request.server.model_service.snapshot()
    return tagged({"model": model}, _model_state(model))


def post_download(request: Request) -> dict[str, object]:
    result = request.server.model_service.start_download()
    state = (
        Outcome.DOWNLOADING
        if bool(result.get("started")) or bool(result.get("busy"))
        else Outcome.MODEL_MISSING
    )
    return tagged(result, state)


def post_cancel(request: Request) -> dict[str, object]:
    return tagged(request.server.model_service.cancel_download(), Outcome.OK)
