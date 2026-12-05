"""Typed outcomes for control-plane routes.

An expected condition is a value: permission missing, no camera, camera busy,
engine stopped, model absent or provider unreachable. Routes answer 200 with
one of these states; a 5xx is reserved for a programming error.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Iterable


class Outcome(str, Enum):
    """Every expected condition a route may report in its ``state`` field."""

    OK = "ok"
    RUNNING = "running"
    STOPPED = "stopped"
    NEEDS_PERMISSION = "needs_permission"
    PERMISSION_DENIED = "permission_denied"
    PERMISSION_GRANTED = "permission_granted"
    NO_DEVICE = "no_device"
    DEVICE_BUSY = "device_busy"
    ENGINE_NOT_RUNNING = "engine_not_running"
    MODEL_MISSING = "model_missing"
    DOWNLOADING = "downloading"
    PROVIDER_UNAVAILABLE = "provider_unavailable"
    INVALID_REQUEST = "invalid_request"
    BUSY = "busy"


# Routes whose response body carries an Outcome ``state``. Everything under
# these prefixes is covered, plus the explicit stream/UI routes below, so a
# new route in an audited area fails the mapping test until it declares its
# states. tests/unit/test_outcomes.py derives this set from ROUTES.
STATEFUL_PREFIXES: tuple[str, ...] = (
    "/v1/gaze/",
    "/v1/displays/",
    "/v1/permissions/",
    "/v1/models",
    "/v1/llm/",
)
STATEFUL_ROUTES: frozenset[tuple[str, str]] = frozenset(
    {
        ("GET", "/v1/events"),
        ("GET", "/v1/voice/stream"),
        ("GET", "/v1/ui/state"),
    }
)


def stateful_routes(routes: Iterable[tuple[str, str]]) -> set[tuple[str, str]]:
    """The (method, path) pairs that must appear in ROUTE_OUTCOMES."""
    out = {
        key
        for key in routes
        if any(key[1].startswith(prefix) for prefix in STATEFUL_PREFIXES)
    }
    out |= {key for key in STATEFUL_ROUTES if key in set(routes)}
    return out


# The states each route may legitimately return. This table is the route
# contract: tests/unit/test_outcomes.py keeps it exhaustive and in sync with
# the enum and the route inventory.
ROUTE_OUTCOMES: dict[tuple[str, str], frozenset[Outcome]] = {
    ("GET", "/v1/gaze/status"): frozenset(
        {
            Outcome.RUNNING,
            Outcome.STOPPED,
            Outcome.NEEDS_PERMISSION,
            Outcome.PERMISSION_DENIED,
            Outcome.NO_DEVICE,
            Outcome.ENGINE_NOT_RUNNING,
        }
    ),
    ("POST", "/v1/gaze/start"): frozenset(
        {
            Outcome.RUNNING,
            Outcome.NEEDS_PERMISSION,
            Outcome.PERMISSION_DENIED,
            Outcome.NO_DEVICE,
            Outcome.DEVICE_BUSY,
            Outcome.ENGINE_NOT_RUNNING,
        }
    ),
    ("POST", "/v1/gaze/stop"): frozenset({Outcome.STOPPED, Outcome.ENGINE_NOT_RUNNING}),
    ("POST", "/v1/gaze/reset"): frozenset(
        {Outcome.RUNNING, Outcome.STOPPED, Outcome.ENGINE_NOT_RUNNING}
    ),
    ("POST", "/v1/gaze/undo"): frozenset(
        {Outcome.RUNNING, Outcome.STOPPED, Outcome.ENGINE_NOT_RUNNING}
    ),
    ("POST", "/v1/gaze/overlay"): frozenset(
        {Outcome.RUNNING, Outcome.STOPPED, Outcome.ENGINE_NOT_RUNNING}
    ),
    ("POST", "/v1/gaze/display-mode"): frozenset(
        {
            Outcome.RUNNING,
            Outcome.STOPPED,
            Outcome.NEEDS_PERMISSION,
            Outcome.PERMISSION_DENIED,
            Outcome.NO_DEVICE,
            Outcome.DEVICE_BUSY,
            Outcome.INVALID_REQUEST,
            Outcome.ENGINE_NOT_RUNNING,
        }
    ),
    ("POST", "/v1/gaze/dev-border"): frozenset(
        {Outcome.RUNNING, Outcome.STOPPED, Outcome.ENGINE_NOT_RUNNING}
    ),
    ("GET", "/v1/displays/rig"): frozenset({Outcome.OK, Outcome.ENGINE_NOT_RUNNING}),
    ("POST", "/v1/displays/rig"): frozenset(
        {Outcome.OK, Outcome.INVALID_REQUEST, Outcome.ENGINE_NOT_RUNNING}
    ),
    ("POST", "/v1/displays/rig/preset"): frozenset(
        {Outcome.OK, Outcome.INVALID_REQUEST, Outcome.ENGINE_NOT_RUNNING}
    ),
    ("GET", "/v1/permissions/setup"): frozenset(
        {
            Outcome.PERMISSION_GRANTED,
            Outcome.NEEDS_PERMISSION,
            Outcome.PERMISSION_DENIED,
            Outcome.ENGINE_NOT_RUNNING,
        }
    ),
    ("POST", "/v1/permissions/setup/request"): frozenset(
        {
            Outcome.PERMISSION_GRANTED,
            Outcome.NEEDS_PERMISSION,
            Outcome.PERMISSION_DENIED,
            Outcome.INVALID_REQUEST,
            Outcome.ENGINE_NOT_RUNNING,
        }
    ),
    ("POST", "/v1/permissions/input"): frozenset(
        {
            Outcome.PERMISSION_GRANTED,
            Outcome.NEEDS_PERMISSION,
            Outcome.PERMISSION_DENIED,
            Outcome.ENGINE_NOT_RUNNING,
        }
    ),
    ("GET", "/v1/models"): frozenset(
        {Outcome.OK, Outcome.MODEL_MISSING, Outcome.DOWNLOADING}
    ),
    ("POST", "/v1/models/download"): frozenset(
        {Outcome.DOWNLOADING, Outcome.MODEL_MISSING}
    ),
    ("POST", "/v1/models/cancel"): frozenset({Outcome.OK}),
    ("GET", "/v1/llm/providers"): frozenset(
        {Outcome.OK, Outcome.PROVIDER_UNAVAILABLE, Outcome.ENGINE_NOT_RUNNING}
    ),
    ("POST", "/v1/llm/select"): frozenset(
        {
            Outcome.OK,
            Outcome.INVALID_REQUEST,
            Outcome.PROVIDER_UNAVAILABLE,
            Outcome.ENGINE_NOT_RUNNING,
        }
    ),
    ("GET", "/v1/llm/options"): frozenset(
        {
            Outcome.OK,
            Outcome.PROVIDER_UNAVAILABLE,
            Outcome.INVALID_REQUEST,
            Outcome.ENGINE_NOT_RUNNING,
        }
    ),
    ("POST", "/v1/llm/configure"): frozenset(
        {
            Outcome.OK,
            Outcome.INVALID_REQUEST,
            Outcome.PROVIDER_UNAVAILABLE,
            Outcome.ENGINE_NOT_RUNNING,
        }
    ),
    ("GET", "/v1/events"): frozenset({Outcome.BUSY}),
    ("GET", "/v1/voice/stream"): frozenset({Outcome.BUSY}),
    ("GET", "/v1/gaze/stream"): frozenset({Outcome.BUSY, Outcome.ENGINE_NOT_RUNNING}),
    ("GET", "/v1/ui/state"): frozenset({Outcome.ENGINE_NOT_RUNNING}),
}


def response(
    state: Outcome, *, detail: str = "", **fields: object
) -> dict[str, object]:
    """A standalone typed outcome body."""
    payload: dict[str, object] = dict(fields)
    payload["state"] = state.value
    if detail:
        payload["detail"] = detail
    return payload


def tagged(
    payload: dict[str, object],
    state: Outcome,
    *,
    detail: str = "",
    **fields: object,
) -> dict[str, object]:
    """Attach one typed outcome to an existing response without dropping fields."""
    out = dict(payload)
    out.update(fields)
    out["state"] = state.value
    if detail:
        out["detail"] = detail
    return out


@dataclass(frozen=True)
class Preflight:
    """The camera's precondition, decided before OpenCV is touched."""

    state: Outcome
    detail: str = ""
    action: str = ""
    permission: str = ""

    @property
    def ok(self) -> bool:
        return self.state is Outcome.OK

    def fields(self) -> dict[str, object]:
        out: dict[str, object] = {}
        if self.detail:
            out["detail"] = self.detail
        if self.action:
            out["action"] = self.action
        if self.permission:
            out["permission"] = self.permission
        return out


def camera_preflight(
    camera_count: int | None, camera_mode: str = "auto"
) -> Preflight:
    """Check TCC, then the device count, before opening a camera."""
    from keyless.platform.base import PermissionState
    from keyless.platform.router import current_host

    if current_host() == "macos":
        from keyless.platform.macos.permissions import check_permission

        info = check_permission("camera")
        if info.state is PermissionState.DENIED or info.state is PermissionState.NEEDS_RESTART:
            return Preflight(
                Outcome.PERMISSION_DENIED,
                detail=info.detail or "Camera access is off for Keyless.",
                action=info.action or "Allow Keyless under Privacy & Security, Camera.",
                permission="camera",
            )
        if info.state is not PermissionState.GRANTED:
            return Preflight(
                Outcome.NEEDS_PERMISSION,
                detail=info.detail or "Camera access has not been granted yet.",
                action=info.action or "Allow camera access when macOS asks.",
                permission="camera",
            )
    if camera_count == 0:
        return Preflight(
            Outcome.NO_DEVICE,
            detail="No camera detected. Connect a camera and try again.",
        )
    if camera_mode == "stereo" and camera_count is not None and camera_count < 2:
        return Preflight(
            Outcome.NO_DEVICE,
            detail="Binocular mode needs two cameras; only one is connected.",
        )
    return Preflight(Outcome.OK)


def camera_failure(exc: BaseException) -> Preflight | None:
    """Map a typed camera exception in the cause chain; None means a real bug."""
    from keyless.platform.base import (
        CameraBusyError,
        CameraPermissionDeniedError,
        CameraUnavailableError,
    )

    for error in _cause_chain(exc):
        if isinstance(error, CameraBusyError):
            return Preflight(
                Outcome.DEVICE_BUSY,
                detail="The camera is in use by another app. Close it, then try again.",
            )
        if isinstance(error, CameraPermissionDeniedError):
            return Preflight(
                Outcome.PERMISSION_DENIED,
                detail="Camera access is off for Keyless.",
                action="Allow Keyless under Privacy & Security, Camera.",
                permission="camera",
            )
        if isinstance(error, CameraUnavailableError):
            return Preflight(
                Outcome.NO_DEVICE,
                detail="No camera detected. Connect a camera and try again.",
            )
        if isinstance(error, PermissionError):
            return Preflight(
                Outcome.PERMISSION_DENIED,
                detail="The OS refused camera access.",
                permission="camera",
            )
    return None


def _cause_chain(exc: BaseException) -> Iterable[BaseException]:
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        current = current.__cause__
