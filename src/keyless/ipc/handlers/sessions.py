"""Session recording and curation resource handlers."""

from __future__ import annotations

import mimetypes
from typing import Any, Callable, TypeVar, cast

from keyless.ipc.http import Request, RequestRejected, Response
from keyless.ipc.outcomes import Outcome, response, tagged

T = TypeVar("T")


def _manager(request: Request) -> Any:
    return request.server.gaze_manager


def _engine_down() -> dict[str, object]:
    return response(
        Outcome.ENGINE_NOT_RUNNING,
        detail="The gaze engine is not running.",
    )


def _body(request: Request) -> dict[str, Any]:
    return cast("dict[str, Any]", request.body())


def _session_call(call: Callable[[], T]) -> T:
    try:
        return call()
    except FileNotFoundError as exc:
        raise RequestRejected(404, {"error": str(exc)}) from exc
    except (ValueError, IndexError) as exc:
        raise RequestRejected(400, {"error": str(exc)}) from exc


def list_sessions(request: Request) -> dict[str, object]:
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    return manager.list_sessions()


def recall_summary(request: Request) -> dict[str, object]:
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    return manager.recall_summary()


def sample_session(request: Request) -> dict[str, object]:
    _body(request)
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    return manager.create_sample_session()


def start_recording(request: Request) -> dict[str, object]:
    payload = _body(request)
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    try:
        return manager.start_recording(
            save_screenshots=bool(payload.get("save_screenshots", True)),
            redact_text=bool(payload.get("redact_text", False)),
            use_ocr=bool(payload.get("use_ocr", True)),
        )
    except PermissionError:
        result = manager.gaze_status()
        result["needs_input_permission"] = True
        result["manual_command"] = request.server.manual_input_command()
        result["error"] = "Input access is off for Keyless."
        return tagged(
            result,
            Outcome.NEEDS_PERMISSION,
            detail="Input access is off for Keyless.",
            permission="input_monitoring",
        )


def stop_recording(request: Request) -> dict[str, object]:
    _body(request)
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    return tagged(manager.stop_recording(), Outcome.STOPPED)


def export_split(request: Request) -> dict[str, object]:
    payload = _body(request)
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    try:
        return manager.export_split(
            out_dir=payload.get("out_dir"),
            seed=int(payload.get("seed", 42)),
        )
    except (ValueError, OSError, TypeError):
        return response(
            Outcome.INVALID_REQUEST,
            detail="Could not write the export to that folder.",
        )


def get_session(request: Request) -> dict[str, object]:
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    session_id = request.params["session_id"]
    return _session_call(lambda: manager.get_session(session_id))


def remove_session(request: Request) -> dict[str, object]:
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    session_id = request.params["session_id"]
    return _session_call(lambda: manager.remove_session(session_id))


def read_blob(request: Request) -> Response:
    manager = _manager(request)
    if manager is None:
        return Response(
            payload=response(
                Outcome.ENGINE_NOT_RUNNING,
                detail="The gaze engine is not running.",
            )
        )
    session_id = request.params["session_id"]
    name = request.params["name"]
    blob = _session_call(lambda: manager.read_blob(session_id, name))
    ctype, _ = mimetypes.guess_type(name)
    return Response.binary(blob, ctype or "application/octet-stream")


def patch_event(request: Request) -> dict[str, object]:
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    session_id = request.params["session_id"]
    index = _index(request.params["index"])
    payload = _body(request)
    return _session_call(lambda: manager.patch_event(session_id, index, payload))


def remove_event(request: Request) -> dict[str, object]:
    manager = _manager(request)
    if manager is None:
        return _engine_down()
    session_id = request.params["session_id"]
    index = _index(request.params["index"])
    return _session_call(lambda: manager.remove_event(session_id, index))


def _index(raw: str) -> int:
    try:
        return int(raw)
    except ValueError as exc:
        raise RequestRejected(400, {"error": str(exc)}) from exc
