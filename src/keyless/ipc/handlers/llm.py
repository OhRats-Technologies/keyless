"""LLM provider resource handlers."""

from __future__ import annotations

from typing import Any, cast

from keyless.ipc.http import Request
from keyless.ipc.outcomes import Outcome, response, tagged

_PROVIDER_UNAVAILABLE = (
    "Provider is not reachable. Start it or choose another provider."
)


def _manager(request: Request) -> Any:
    return request.server.gaze_manager


def _body(request: Request) -> dict[str, Any]:
    return cast("dict[str, Any]", request.body())


def _engine_down() -> dict[str, object]:
    return response(
        Outcome.ENGINE_NOT_RUNNING,
        detail="The gaze engine is not running.",
    )


def _provider_state(payload: dict[str, object]) -> Outcome:
    providers = payload.get("providers")
    active_id = str(payload.get("active_id", ""))
    if not isinstance(providers, list):
        return Outcome.PROVIDER_UNAVAILABLE
    active = next(
        (
            item
            for item in providers
            if isinstance(item, dict) and str(item.get("id", "")) == active_id
        ),
        None,
    )
    if active is None or not bool(active.get("ready")):
        return Outcome.PROVIDER_UNAVAILABLE
    return Outcome.OK


def providers(request: Request) -> dict[str, object]:
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    payload = manager.llm_providers_summary()
    return tagged(payload, _provider_state(payload))


def select_provider(request: Request) -> dict[str, object]:
    payload = _body(request)
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    try:
        result = manager.select_llm_provider(str(payload.get("id", "auto")))
    except ValueError:
        return tagged(
            manager.llm_providers_summary(),
            Outcome.INVALID_REQUEST,
            detail="That provider is not in the list.",
        )
    return tagged(result, Outcome.OK)


def provider_options(request: Request) -> dict[str, object]:
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    preset_id = request.query.get("id", "") or manager.llm_providers_summary()[
        "active_id"
    ]
    force = request.query.get("force", "0") in ("1", "true", "yes")
    try:
        payload = manager.llm_provider_options(preset_id, force=force)
    except Exception:
        return response(
            Outcome.PROVIDER_UNAVAILABLE,
            detail=_PROVIDER_UNAVAILABLE,
            id=preset_id,
            models=[],
            efforts=[],
            error="",
        )
    if payload.get("error"):
        result = dict(payload)
        result["error"] = _PROVIDER_UNAVAILABLE
        return tagged(result, Outcome.PROVIDER_UNAVAILABLE)
    return tagged(payload, Outcome.OK)


def configure(request: Request) -> dict[str, object]:
    payload = _body(request)
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    try:
        result = manager.configure_llm(
            model=payload.get("model") if "model" in payload else None,
            reasoning_effort=(
                payload.get("reasoning_effort")
                if "reasoning_effort" in payload
                else None
            ),
            preset=payload.get("preset") if "preset" in payload else None,
            api_key=payload.get("api_key") if "api_key" in payload else None,
        )
    except (ValueError, TypeError, RuntimeError) as exc:
        return tagged(
            manager.llm_providers_summary(),
            Outcome.INVALID_REQUEST,
            detail=str(exc) or "That model setting is not valid.",
        )
    return tagged(result, Outcome.OK)
