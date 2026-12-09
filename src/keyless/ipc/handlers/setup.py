"""Setup resource handlers: the engine-owned cross-platform onboarding flow."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from keyless.config.schema import AppConfig
from keyless.core.onboarding import (
    PERMISSION_COPY,
    STEP_TABLE,
    IllegalOnboardingTransition,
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


def _permission_steps(server: "ControlServer") -> list[dict[str, Any]]:
    host = _host()
    if host == "macos":
        from keyless.platform.macos.permissions import eye_setup_status

        return [dict(step) for step in eye_setup_status()]
    if host == "linux":
        try:
            from keyless.platform.capabilities import detect_capabilities

            report = detect_capabilities(paths=server.paths)
            steps: list[dict[str, Any]] = []
            for pid in ("input_injection", "microphone", "camera"):
                info = report.permissions.get(pid)
                if info is None:
                    continue
                raw_state = str(getattr(info.state, "value", info.state)).lower()
                state = (
                    "granted"
                    if raw_state == "granted"
                    else ("denied" if raw_state == "denied" else "unknown")
                )
                steps.append(
                    {
                        "id": pid,
                        "state": state,
                        "needs_restart": raw_state == "needs_restart",
                        "pane_url": "",
                        "detail": str(getattr(info, "detail", "") or ""),
                        "action_hint": str(getattr(info, "action", "") or ""),
                    }
                )
            return steps
        except Exception:
            return []
    return []


def permission_rows(steps: list[dict[str, Any]]) -> list[dict[str, object]]:
    rows: list[dict[str, object]] = []
    for step in steps:
        permission_id = str(step.get("id", ""))
        copy = PERMISSION_COPY.get(permission_id)
        rows.append(
            {
                **step,
                "title": copy.title if copy else permission_id.replace("_", " ").capitalize(),
                "detail": str(step.get("detail") or (copy.detail if copy else "")),
            }
        )
    return rows


def setup_snapshot(server: "ControlServer") -> dict[str, object]:
    """One engine-owned view of setup: the step table, current step, config mode, and grants."""
    flow = OnboardingFlow(server.paths)
    permissions = permission_rows(_permission_steps(server))
    cfg = AppConfig.load(server.paths.settings_path)
    return {
        "schema_version": 2,
        "host": _host(),
        "steps": [spec.as_dict() for spec in STEP_TABLE],
        "current": flow.spec.as_dict(),
        "state": flow.state.as_dict(),
        "complete": flow.is_complete,
        "auto_open": not flow.is_complete,
        "permissions": permissions,
        "model": server.model_service.snapshot(),
        "config": {
            "always_on_voice": cfg.always_on_voice,
            "wake_word_enabled": cfg.wake_word_enabled,
            "silent_blink_mode": cfg.silent_blink_mode,
        },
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
