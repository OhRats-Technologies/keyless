"""Setup resource handlers: the engine-owned onboarding flow."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from keyless.core.onboarding import (
    PERMISSION_COPY,
    STEP_TABLE,
    IllegalOnboardingTransition,
    OnboardingEvent,
    OnboardingFlow,
    OnboardingStep,
)
from keyless.ipc.http import Request, RequestRejected

if TYPE_CHECKING:
    from keyless.ipc.control import ControlServer


def setup_state(server: "ControlServer") -> dict[str, object]:
    """Cheap setup progress for the change stream; no permission probes."""
    return OnboardingFlow(server.paths).state.as_dict()


def _host() -> str:
    from keyless.platform.router import current_host

    return current_host()


def _permission_steps() -> list[dict[str, Any]]:
    if _host() != "macos":
        return []
    from keyless.platform.macos.permissions import eye_setup_status

    return [dict(step) for step in eye_setup_status()]


def permission_rows(steps: list[dict[str, Any]]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for step in steps:
        permission_id = str(step.get("id", ""))
        copy = PERMISSION_COPY.get(permission_id)
        rows.append(
            {
                **step,
                "title": copy.title if copy else permission_id.replace("_", " ").capitalize(),
                "detail": copy.detail if copy else "",
            }
        )
    return rows


def _auto_open(rows: list[dict[str, object]]) -> bool:
    return any(
        row.get("state") != "granted" or bool(row.get("needs_restart")) for row in rows
    )


def setup_snapshot(server: "ControlServer") -> dict[str, object]:
    """One engine-owned view of setup: the step table, current step and grants."""
    flow = OnboardingFlow(server.paths)
    permissions = permission_rows(_permission_steps())
    return {
        "schema_version": 2,
        "host": _host(),
        "steps": [spec.as_dict() for spec in STEP_TABLE],
        "current": flow.spec.as_dict(),
        "state": flow.state.as_dict(),
        "complete": flow.is_complete,
        "auto_open": not flow.is_complete and _auto_open(permissions),
        "permissions": permissions,
        "model": server.model_service.snapshot(),
    }


def apply_setup_action(
    server: "ControlServer", action: str, step: str | None
) -> dict[str, object]:
    flow = OnboardingFlow(server.paths)
    try:
        if action == "reset":
            flow.reset()
        elif action == "go_to" and step is not None:
            flow.go_to(OnboardingStep(step))
        elif action == "advance":
            flow.advance()
        elif action == "back":
            flow.back()
        elif action == "complete":
            flow.go_to(OnboardingStep.DONE)
        else:
            raise ValueError(f"unknown setup action {action!r}")
    except (ValueError, IllegalOnboardingTransition) as exc:
        raise ValueError(str(exc)) from exc
    return setup_snapshot(server)


def get_setup(request: Request) -> dict[str, object]:
    return setup_snapshot(request.server)


def post_setup(request: Request) -> dict[str, object]:
    payload = request.body()
    action = str(payload.get("action", ""))
    raw_step = payload.get("step")
    step = raw_step if isinstance(raw_step, str) else None
    try:
        return apply_setup_action(request.server, action, step)
    except ValueError as exc:
        raise RequestRejected(400, {"error": str(exc)}) from exc
