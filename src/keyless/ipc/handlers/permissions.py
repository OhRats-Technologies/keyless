"""Permission resource handlers: capabilities prompt and setup rows."""

from __future__ import annotations

from keyless.config.paths import AppPaths
from keyless.ipc.http import Request, RequestRejected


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


def _gaze_manager(request: Request):
    manager = request.server.gaze_manager
    if manager is None:
        raise RequestRejected(503, {"error": "gaze manager not available"})
    return manager


def get_permissions_setup(request: Request) -> dict[str, object]:
    return _gaze_manager(request).permission_setup()


def post_permission_request(request: Request) -> dict[str, object]:
    permission_id = str(request.body().get("id", ""))
    try:
        return _gaze_manager(request).request_setup_permission(permission_id)
    except ValueError as exc:
        raise RequestRejected(400, {"error": str(exc)}) from exc


def post_input_permission(request: Request) -> dict[str, object]:
    return _gaze_manager(request).grant_input_permission()
