"""Setup resource handlers: the engine-owned onboarding flow."""

from __future__ import annotations

from typing import TYPE_CHECKING

from keyless.core.onboarding import STEPS, OnboardingFlow, OnboardingStep
from keyless.ipc.http import Request, RequestRejected, Response

if TYPE_CHECKING:
    from keyless.ipc.control import ControlServer


def setup_snapshot(server: "ControlServer") -> dict[str, object]:
    """One engine-owned view of setup for every shell."""
    flow = OnboardingFlow(server.paths)
    return {
        "schema_version": 1,
        "steps": [step.value for step in STEPS],
        "state": flow.state.as_dict(),
        "complete": flow.is_complete,
        # The legacy calibration gate is retired; voice control is ready now.
        "calibration": {
            "path": "",
            "ready": True,
            "running": False,
            "legacy_removed": True,
        },
        "model": server.model_service.snapshot(),
    }


def apply_setup_action(
    server: "ControlServer", action: str, step: str | None
) -> dict[str, object]:
    flow = OnboardingFlow(server.paths)
    if action == "reset":
        flow.reset()
    elif action == "go_to" and step in {item.value for item in STEPS}:
        flow.go_to(OnboardingStep(step))
    elif action == "advance":
        flow.advance(skipped=step == "skipped")
    elif action == "back":
        flow.back()
    elif action == "complete":
        flow.go_to(OnboardingStep.READY)
        flow.advance()
    else:
        raise ValueError(f"unknown setup action {action!r}")
    return setup_snapshot(server)


def launch_calibration() -> dict[str, object]:
    """The legacy calibration engine is gone; the new model is not shipped yet."""
    return {
        "started": False,
        "running": False,
        "disabled": True,
        "message": (
            "The legacy calibration engine has been removed. "
            "The target-level gaze model v2 is not installed yet; "
            "voice control remains available."
        ),
    }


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


def post_calibrate(_request: Request) -> Response:
    result = launch_calibration()
    status = 200 if (result["started"] or result["running"] or result["disabled"]) else 500
    return Response(payload=result, status=status)
