"""System-wide control-plane handlers: status, capabilities, runtime and devices."""

from __future__ import annotations

import sys
from pathlib import Path

import keyless
from keyless.ipc.http import Request, RequestRejected, send_json


def _status_dict(request: Request) -> dict[str, object]:
    status = request.server.controller.status
    return {"state": status.state.value, "detail": status.detail}


def status(request: Request) -> dict[str, object]:
    return _status_dict(request)


def capabilities(request: Request) -> dict[str, object]:
    from keyless.platform.capabilities import detect_capabilities

    return detect_capabilities(paths=request.server.paths).as_dict()


def doctor(request: Request) -> dict[str, object]:
    collect = request.server.doctor
    if collect is None:
        raise RequestRejected(503, {"error": "doctor collector not registered"})
    return collect()


def runtime(request: Request) -> dict[str, object]:
    return {
        "python": sys.executable,
        "args": [],
        "cwd": str(Path(keyless.__file__).resolve().parent.parent),
    }


def start(request: Request) -> dict[str, object]:
    request.server.controller.start()
    return _status_dict(request)


def pause(request: Request) -> dict[str, object]:
    request.server.controller.pause()
    return _status_dict(request)


def app_restart(request: Request) -> None:
    send_json(request.raw, {"restarting": True})
    manager = request.server.gaze_manager
    if manager is not None:
        manager.restart_process()


def commands(_request: Request) -> dict[str, object]:
    from keyless.core.commands import commands_as_dicts

    return {"categories": commands_as_dicts()}


def _gaze_manager(request: Request):
    manager = request.server.gaze_manager
    if manager is None:
        raise RequestRejected(503, {"error": "gaze manager not available"})
    return manager


def audio_devices(request: Request) -> dict[str, object]:
    return _gaze_manager(request).audio_input_devices()


def camera_devices(request: Request) -> dict[str, object]:
    return _gaze_manager(request).camera_devices()
