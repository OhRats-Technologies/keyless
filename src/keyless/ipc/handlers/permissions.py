"""Permission resource handlers: capabilities prompt and setup rows."""

from __future__ import annotations

from typing import Any

from keyless.config.paths import AppPaths
from keyless.ipc.http import Request
from keyless.ipc.outcomes import Outcome, response, tagged


def request_permission(paths: AppPaths, permission_id: str) -> dict[str, object]:
    """Ask the platform to prompt for one permission row's grant."""
    from keyless.platform.capabilities import detect_capabilities
    from keyless.platform.router import current_host

    report = detect_capabilities(paths=paths)
    info = report.permissions.get(permission_id)
    if info is None:
        raise ValueError(f"unknown permission {permission_id!r}")
    prompted = False
    if current_host() == "macos":
        from keyless.platform.macos import permissions as mac_permissions

        if permission_id in ("accessibility", "input_injection"):
            prompted = mac_permissions.prompt_accessibility_trust() is not None
    return {
        "permission": permission_id,
        "state": info.state.value,
        "prompted": prompted,
        "action": info.action,
        "detail": info.detail,
    }


def _manager(request: Request) -> Any:
    return request.server.gaze_manager


def _engine_down() -> dict[str, object]:
    return response(
        Outcome.ENGINE_NOT_RUNNING,
        detail="The gaze engine is not running.",
    )


def _steps(payload: dict[str, object]) -> list[dict[str, Any]]:
    raw = payload.get("steps")
    if not isinstance(raw, list):
        return []
    return [step for step in raw if isinstance(step, dict)]


def _summary_state(steps: list[dict[str, Any]]) -> Outcome:
    if not steps:
        return Outcome.OK
    states = {str(step.get("state", "")) for step in steps}
    if "denied" in states:
        return Outcome.PERMISSION_DENIED
    if states == {"granted"}:
        return Outcome.PERMISSION_GRANTED
    return Outcome.NEEDS_PERMISSION


def get_permissions_setup(request: Request) -> dict[str, object]:
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    payload = manager.permission_setup()
    steps = _steps(payload)
    return tagged(payload, _summary_state(steps))


def post_permission_request(request: Request) -> dict[str, object]:
    permission_id = str(request.body().get("id", "")).strip()
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    if not permission_id:
        return response(
            Outcome.INVALID_REQUEST, detail="Choose the permission to request."
        )
    try:
        payload = manager.request_setup_permission(permission_id)
    except ValueError:
        return response(
            Outcome.INVALID_REQUEST, detail="That permission is not available."
        )
    steps = _steps(payload)
    target = next(
        (step for step in steps if str(step.get("id", "")) == permission_id), None
    )
    target_state = str(target.get("state", "")) if target else ""
    outcome = str(payload.get("outcome", ""))
    if target_state == "denied":
        state = Outcome.PERMISSION_DENIED
    elif outcome == "granted" or target_state == "granted":
        state = Outcome.PERMISSION_GRANTED
    else:
        state = Outcome.NEEDS_PERMISSION
    return tagged(payload, state)


def post_input_permission(request: Request) -> dict[str, object]:
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    payload = manager.grant_input_permission()
    state = (
        Outcome.PERMISSION_GRANTED
        if bool(payload.get("ok"))
        else Outcome.NEEDS_PERMISSION
    )
    return tagged(payload, state)
