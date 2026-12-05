"""Gaze and display-rig resource handlers."""

from __future__ import annotations

from typing import Any, cast

from keyless.ipc.http import Request
from keyless.ipc.outcomes import (
    Outcome,
    Preflight,
    camera_failure,
    camera_preflight,
    response,
    tagged,
)


def _manager(request: Request) -> Any:
    return request.server.gaze_manager


def _body(request: Request) -> dict[str, Any]:
    return cast("dict[str, Any]", request.body())


def _engine_down() -> dict[str, object]:
    return response(
        Outcome.ENGINE_NOT_RUNNING,
        detail="The gaze engine is not running.",
        running=False,
    )


def _camera_count(payload: dict[str, object]) -> int | None:
    cameras = payload.get("available_cameras")
    return len(cameras) if isinstance(cameras, list) else None


def _decorate(payload: dict[str, object], pre: Preflight) -> dict[str, object]:
    out = dict(payload)
    if out.get("last_error"):
        out["last_error"] = pre.detail or "Eyes are stopped."
    return tagged(out, pre.state, **pre.fields())


def _tag_status(payload: dict[str, object]) -> dict[str, object]:
    if payload.get("running"):
        return tagged(payload, Outcome.RUNNING)
    pre = camera_preflight(_camera_count(payload))
    if not pre.ok:
        return _decorate(payload, pre)
    return _decorate(payload, Preflight(Outcome.STOPPED))


def gaze_status(request: Request) -> dict[str, object]:
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    return _tag_status(manager.gaze_status())


def gaze_start(request: Request) -> dict[str, object]:
    payload = _body(request)
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    camera_mode = str(payload.get("camera_mode", "auto"))
    current = manager.gaze_status()
    if current.get("running"):
        # Start while running is a no-op, even if a precondition changed.
        return tagged(current, Outcome.RUNNING)
    pre = camera_preflight(None, camera_mode)
    if not pre.ok:
        return response(pre.state, **pre.fields(), running=False)
    pre = camera_preflight(_camera_count(current), camera_mode)
    if not pre.ok:
        return _decorate(current, pre)
    try:
        result = manager.start_gaze(
            camera_mode=camera_mode,
            min_clicks=int(payload.get("min_clicks", 5)),
            ridge_alpha=float(payload.get("ridge_alpha", 0.01)),
            adapt_clicks=bool(payload.get("adapt_clicks", True)),
        )
    except Exception as exc:
        failure = camera_failure(exc)
        if failure is None:
            raise
        return _decorate(manager.gaze_status(), failure)
    return tagged(result, Outcome.RUNNING)


def gaze_stop(request: Request) -> dict[str, object]:
    _body(request)
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    result = manager.stop_gaze()
    return tagged(result, Outcome.STOPPED)


def gaze_reset(request: Request) -> dict[str, object]:
    _body(request)
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    return _tag_status(manager.reset_adaptation())


def gaze_undo(request: Request) -> dict[str, object]:
    _body(request)
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    return _tag_status(manager.undo_last_click())


def gaze_overlay(request: Request) -> dict[str, object]:
    payload = _body(request)
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    return _tag_status(manager.set_overlay_enabled(bool(payload.get("enabled", True))))


def gaze_display_mode(request: Request) -> dict[str, object]:
    from keyless.gaze.monocular import DISPLAY_MODES

    payload = _body(request)
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    mode = str(payload.get("mode", "all")).strip().lower()
    connector = payload.get("connector")
    selected = connector if isinstance(connector, str) else None
    if mode not in DISPLAY_MODES:
        return tagged(
            manager.gaze_status(),
            Outcome.INVALID_REQUEST,
            detail=f"mode must be one of {', '.join(DISPLAY_MODES)}.",
        )
    try:
        result = manager.set_display_mode(mode, selected)
    except ValueError:
        return tagged(
            manager.gaze_status(),
            Outcome.INVALID_REQUEST,
            detail=f"mode must be one of {', '.join(DISPLAY_MODES)}.",
        )
    except Exception as exc:
        failure = camera_failure(exc)
        if failure is None:
            raise
        return _decorate(manager.gaze_status(), failure)
    return _tag_status(result)


def gaze_dev_border(request: Request) -> dict[str, object]:
    payload = _body(request)
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    return _tag_status(
        manager.set_dev_monitor_border(bool(payload.get("enabled", False)))
    )


def get_display_rig(request: Request) -> dict[str, object]:
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    return tagged(manager.get_display_rig(), Outcome.OK)


def save_display_rig(request: Request) -> dict[str, object]:
    payload = _body(request)
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    try:
        result = manager.save_display_rig(payload)
    except (ValueError, TypeError):
        return tagged(
            manager.get_display_rig(),
            Outcome.INVALID_REQUEST,
            detail="Send one or more displays that match a connected screen.",
        )
    return tagged(result, Outcome.OK)


def apply_rig_preset(request: Request) -> dict[str, object]:
    payload = _body(request)
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    try:
        gap_mm = float(payload.get("gap_mm", 25.0))
        distance_mm = float(payload.get("distance_mm", 600.0))
    except (TypeError, ValueError):
        return tagged(
            manager.get_display_rig(),
            Outcome.INVALID_REQUEST,
            detail="gap_mm and distance_mm must be numbers.",
        )
    try:
        result = manager.apply_rig_preset(
            str(payload.get("preset", "flat")),
            gap_mm=gap_mm,
            distance_mm=distance_mm,
        )
    except (ValueError, TypeError):
        return tagged(
            manager.get_display_rig(),
            Outcome.INVALID_REQUEST,
            detail="That display preset is not available.",
        )
    return tagged(result, Outcome.OK)
