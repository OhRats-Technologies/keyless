"""Session recording and curation resource handlers."""

from __future__ import annotations

import mimetypes
from typing import Any, Callable, TypeVar, cast

from keyless.ipc.http import Request, RequestRejected, Response

T = TypeVar("T")


def _manager(request: Request):
    manager = request.server.gaze_manager
    if manager is None:
        raise RequestRejected(503, {"error": "gaze manager not available"})
    return manager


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
    return _manager(request).list_sessions()


def recall_summary(request: Request) -> dict[str, object]:
    return _manager(request).recall_summary()


def sample_session(request: Request) -> dict[str, object]:
    _body(request)
    return _manager(request).create_sample_session()


def start_recording(request: Request) -> dict[str, object]:
    payload = _body(request)
    try:
        return _manager(request).start_recording(
            save_screenshots=bool(payload.get("save_screenshots", True)),
            redact_text=bool(payload.get("redact_text", False)),
            use_ocr=bool(payload.get("use_ocr", True)),
        )
    except PermissionError as exc:
        raise RequestRejected(
            403,
            {
                "error": str(exc),
                "needs_input_permission": True,
                "manual_command": request.server.manual_input_command(),
            },
        ) from exc
    except Exception as exc:
        raise RequestRejected(500, {"error": str(exc)}) from exc


def stop_recording(request: Request) -> dict[str, object]:
    _body(request)
    return _manager(request).stop_recording()


def export_split(request: Request) -> dict[str, object]:
    payload = _body(request)
    try:
        return _manager(request).export_split(
            out_dir=payload.get("out_dir"),
            seed=int(payload.get("seed", 42)),
        )
    except Exception as exc:
        raise RequestRejected(400, {"error": str(exc)}) from exc


def get_session(request: Request) -> dict[str, object]:
    session_id = request.params["session_id"]
    return _session_call(lambda: _manager(request).get_session(session_id))


def remove_session(request: Request) -> dict[str, object]:
    session_id = request.params["session_id"]
    return _session_call(lambda: _manager(request).remove_session(session_id))


def read_blob(request: Request) -> Response:
    session_id = request.params["session_id"]
    name = request.params["name"]
    blob = _session_call(lambda: _manager(request).read_blob(session_id, name))
    ctype, _ = mimetypes.guess_type(name)
    return Response.binary(blob, ctype or "application/octet-stream")


def patch_event(request: Request) -> dict[str, object]:
    session_id = request.params["session_id"]
    index = _index(request.params["index"])
    payload = _body(request)
    return _session_call(
        lambda: _manager(request).patch_event(session_id, index, payload)
    )


def remove_event(request: Request) -> dict[str, object]:
    session_id = request.params["session_id"]
    index = _index(request.params["index"])
    return _session_call(lambda: _manager(request).remove_event(session_id, index))


def _index(raw: str) -> int:
    try:
        return int(raw)
    except ValueError as exc:
        raise RequestRejected(400, {"error": str(exc)}) from exc
