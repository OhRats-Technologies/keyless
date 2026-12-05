"""Model resource handlers: pinned speech model status and download jobs."""

from __future__ import annotations

from keyless.ipc.http import Request, Response


def get_models(request: Request) -> dict[str, object]:
    return {"model": request.server.model_service.snapshot()}


def post_download(request: Request) -> Response:
    result = request.server.model_service.start_download()
    return Response(payload=result, status=409 if result.get("busy") else 200)


def post_cancel(request: Request) -> dict[str, object]:
    return request.server.model_service.cancel_download()
