"""LLM provider resource handlers."""

from __future__ import annotations

from typing import Any, cast

from keyless.ipc.http import Request, RequestRejected


def _manager(request: Request):
    manager = request.server.gaze_manager
    if manager is None:
        raise RequestRejected(503, {"error": "gaze manager not available"})
    return manager


def _body(request: Request) -> dict[str, Any]:
    return cast("dict[str, Any]", request.body())


def providers(request: Request) -> dict[str, object]:
    return _manager(request).llm_providers_summary()


def select_provider(request: Request) -> dict[str, object]:
    payload = _body(request)
    try:
        return _manager(request).select_llm_provider(str(payload.get("id", "auto")))
    except ValueError as exc:
        raise RequestRejected(400, {"error": str(exc)}) from exc


def provider_options(request: Request) -> dict[str, object]:
    manager = _manager(request)
    preset_id = request.query.get("id", "") or manager.llm_providers_summary()["active_id"]
    force = request.query.get("force", "0") in ("1", "true", "yes")
    try:
        return manager.llm_provider_options(preset_id, force=force)
    except Exception as exc:
        raise RequestRejected(
            502,
            {"error": f"Provider probe failed: {exc}", "models": [], "efforts": []},
        ) from exc


def configure(request: Request) -> dict[str, object]:
    payload = _body(request)
    return _manager(request).configure_llm(
        model=payload.get("model") if "model" in payload else None,
        reasoning_effort=(
            payload.get("reasoning_effort") if "reasoning_effort" in payload else None
        ),
    )
