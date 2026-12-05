"""System-wide control-plane handlers: status, capabilities, runtime and devices."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import keyless
from keyless.ipc.http import Request, send_json
from keyless.ipc.outcomes import Outcome, response


def _status_dict(request: Request) -> dict[str, object]:
    status = request.server.controller.status
    detail = status.detail
    if status.state.value == "error" and detail.startswith("Could not start:"):
        detail = "The engine could not start. Check the log for details."
    return {"state": status.state.value, "detail": detail}


def status(request: Request) -> dict[str, object]:
    return _status_dict(request)


def capabilities(request: Request) -> dict[str, object]:
    from keyless.platform.capabilities import detect_capabilities

    return detect_capabilities(paths=request.server.paths).as_dict()


def doctor(request: Request) -> dict[str, object]:
    collect = request.server.doctor
    if collect is None:
        return response(
            Outcome.ENGINE_NOT_RUNNING,
            detail="Diagnostics are not available in this process.",
            sections=[],
        )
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
        try:
            manager.restart_process(on_before_exit=request.server.controller.quit)
        except TypeError:
            manager.restart_process()


def commands(_request: Request) -> dict[str, object]:
    from keyless.core.commands import commands_as_dicts

    return {"categories": commands_as_dicts()}


def _manager(request: Request) -> Any:
    return request.server.gaze_manager


def _device_outcome(request: Request, **fields: object) -> dict[str, object]:
    return response(
        Outcome.ENGINE_NOT_RUNNING,
        detail="The gaze engine is not running.",
        **fields,
    )


def audio_devices(request: Request) -> dict[str, object]:
    manager = _manager(request)
    if manager is None:
        return _device_outcome(request, devices=[], selected="", error="")
    return manager.audio_input_devices()


def camera_devices(request: Request) -> dict[str, object]:
    manager = _manager(request)
    if manager is None:
        return _device_outcome(
            request,
            devices=[],
            selected={"cam1_by_id": "", "cam2_by_id": ""},
            camera_mode="auto",
            error="",
        )
    return manager.camera_devices()
