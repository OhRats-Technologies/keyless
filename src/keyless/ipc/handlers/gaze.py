"""Gaze and display-rig resource handlers."""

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


def gaze_status(request: Request) -> dict[str, object]:
    return _manager(request).gaze_status()


def gaze_start(request: Request) -> dict[str, object]:
    payload = _body(request)
    try:
        return _manager(request).start_gaze(
            camera_mode=str(payload.get("camera_mode", "auto")),
            min_clicks=int(payload.get("min_clicks", 5)),
            ridge_alpha=float(payload.get("ridge_alpha", 0.01)),
            adapt_clicks=bool(payload.get("adapt_clicks", True)),
        )
    except Exception as exc:
        raise RequestRejected(500, {"error": str(exc)}) from exc


def gaze_stop(request: Request) -> dict[str, object]:
    _body(request)
    return _manager(request).stop_gaze()


def gaze_reset(request: Request) -> dict[str, object]:
    _body(request)
    return _manager(request).reset_adaptation()


def gaze_undo(request: Request) -> dict[str, object]:
    _body(request)
    return _manager(request).undo_last_click()


def gaze_overlay(request: Request) -> dict[str, object]:
    payload = _body(request)
    return _manager(request).set_overlay_enabled(bool(payload.get("enabled", True)))


def gaze_display_mode(request: Request) -> dict[str, object]:
    payload = _body(request)
    connector = payload.get("connector")
    try:
        return _manager(request).set_display_mode(
            str(payload.get("mode", "all")),
            connector if isinstance(connector, str) else None,
        )
    except ValueError as exc:
        raise RequestRejected(400, {"error": str(exc)}) from exc


def gaze_dev_border(request: Request) -> dict[str, object]:
    payload = _body(request)
    return _manager(request).set_dev_monitor_border(
        bool(payload.get("enabled", False))
    )


def get_display_rig(request: Request) -> dict[str, object]:
    return _manager(request).get_display_rig()


def save_display_rig(request: Request) -> dict[str, object]:
    payload = _body(request)
    try:
        return _manager(request).save_display_rig(payload)
    except Exception as exc:
        raise RequestRejected(400, {"error": str(exc)}) from exc


def apply_rig_preset(request: Request) -> dict[str, object]:
    payload = _body(request)
    return _manager(request).apply_rig_preset(
        str(payload.get("preset", "flat")),
        gap_mm=float(payload.get("gap_mm", 25.0)),
        distance_mm=float(payload.get("distance_mm", 600.0)),
    )


def calibration_status(request: Request) -> dict[str, object]:
    return _manager(request).calibration_status()


def calibration_start(request: Request) -> dict[str, object]:
    payload = _body(request)
    try:
        return _manager(request).start_calibration(
            connector=payload.get("connector") or None,
            use_overlay=bool(payload.get("use_overlay", True)),
        )
    except Exception as exc:
        raise RequestRejected(500, {"error": str(exc)}) from exc


def calibration_viewport(request: Request) -> dict[str, object]:
    payload = _body(request)
    return _manager(request).set_calibration_viewport(
        bool(payload.get("fullscreen"))
    )


def calibration_cancel(request: Request) -> dict[str, object]:
    _body(request)
    return _manager(request).cancel_calibration()


def calibration_forget(request: Request) -> dict[str, object]:
    _body(request)
    return _manager(request).forget_calibration()
