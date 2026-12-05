"""Server-sent event streams: state, voice and gaze."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any, Callable

from keyless.ipc.handlers.setup import setup_state
from keyless.ipc.http import Request
from keyless.ipc.outcomes import Outcome, response

if TYPE_CHECKING:
    from keyless.ipc.control import ControlServer


def event_snapshot(server: "ControlServer") -> dict[str, object]:
    """Compact change-detector payload for SSE; shells refetch full state."""
    from keyless.platform.capabilities import detect_capabilities

    status = server.controller.status
    caps = detect_capabilities(paths=server.paths).as_dict()
    recent = server.history.recent(1)
    return {
        "status": {"state": status.state.value, "detail": status.detail},
        "capabilities": caps.get("capabilities", {}),
        "permissions": caps.get("permissions", {}),
        "setup": setup_state(server),
        "model": server.model_service.snapshot(),
        "history_latest": recent[0] if recent else None,
    }


def _open_sse(request: Request) -> None:
    raw = request.raw
    raw.send_response(200)
    raw.send_header("Content-Type", "text/event-stream")
    raw.send_header("Cache-Control", "no-cache")
    raw.send_header("Connection", "keep-alive")
    raw.end_headers()


def _with_slot(
    request: Request, busy_detail: str, loop: Callable[[], None]
) -> dict[str, object] | None:
    """Take one stream slot; when the server is full, answer a typed state."""
    server = request.server
    with server._event_lock:
        if len(server._event_streams) >= server._MAX_EVENT_STREAMS:
            return response(Outcome.BUSY, detail=busy_detail)
        server._event_streams.add(request.raw)
    try:
        loop()
    except (BrokenPipeError, ConnectionResetError, OSError):
        pass
    finally:
        with server._event_lock:
            server._event_streams.discard(request.raw)
    return None


def serve_events(request: Request) -> dict[str, object] | None:
    return _with_slot(
        request, "Too many concurrent event streams.", lambda: _events_loop(request)
    )


def _events_loop(request: Request) -> None:
    server = request.server
    _open_sse(request)
    last: dict[str, object] | None = None
    ticks = 0
    while not server._events_stop.is_set():
        try:
            snapshot = event_snapshot(server)
        except Exception:
            snapshot = None
        if snapshot is not None and snapshot != last:
            payload = "event: state\ndata: " + json.dumps(
                snapshot, default=str
            ) + "\n\n"
            request.raw.wfile.write(payload.encode())
            request.raw.wfile.flush()
            last = snapshot
        ticks += 1
        if ticks % 15 == 0:
            request.raw.wfile.write(b": ping\n\n")
            request.raw.wfile.flush()
        server._events_stop.wait(server._EVENT_POLL_S)


def serve_voice(request: Request) -> dict[str, object] | None:
    return _with_slot(
        request, "Too many concurrent streams.", lambda: _voice_loop(request)
    )


def _voice_loop(request: Request) -> None:
    from keyless.ipc.transcript import (
        assistant_path_for,
        level_path_for,
        read_assistant_state,
        read_level,
        read_transcript,
    )

    server = request.server
    _open_sse(request)
    transcript_path = server.paths.transcript_path
    level_path = level_path_for(transcript_path)
    assistant_path = assistant_path_for(transcript_path)
    last: tuple[float, int, bool, int] | None = None
    idle = 0
    while not server._events_stop.is_set():
        level = read_level(level_path)
        rms = level.rms if level is not None and level.age_s < 0.5 else 0.0
        transcript = read_transcript(transcript_path)
        assistant = read_assistant_state(assistant_path)
        assistant_dict = (
            assistant.as_dict()
            if assistant is not None and assistant.age_s < 18.0
            else None
        )
        frame = {
            "rms": round(min(1.0, rms), 4),
            "text": transcript.text if transcript is not None else "",
            "final": transcript.final if transcript is not None else True,
            "seq": transcript.seq if transcript is not None else 0,
            "age_s": round(transcript.age_s, 2) if transcript is not None else None,
            "assistant": assistant_dict,
        }
        a_seq = assistant.seq if assistant_dict is not None and assistant is not None else 0
        key = (frame["rms"], frame["seq"], frame["final"], a_seq)
        idle += 1
        if key != last or idle >= 30:
            request.raw.wfile.write(
                b"event: voice\ndata: "
                + json.dumps(frame, separators=(",", ":")).encode()
                + b"\n\n"
            )
            request.raw.wfile.flush()
            last, idle = key, 0
        if server._events_stop.wait(0.05):
            break


def serve_gaze(request: Request) -> dict[str, object] | None:
    manager = request.server.gaze_manager
    if manager is None:
        return response(
            Outcome.ENGINE_NOT_RUNNING,
            detail="The gaze engine is not running.",
            running=False,
        )
    return _with_slot(
        request, "Too many concurrent streams.", lambda: _gaze_loop(request, manager)
    )


def _gaze_loop(request: Request, manager: Any) -> None:
    server = request.server
    _open_sse(request)
    last_rig_ver = -1
    while not server._events_stop.is_set():
        snap, last_rig_ver = manager.gaze_stream_tick(last_rig_ver)
        payload = json.dumps(snap, separators=(",", ":"), default=str).encode()
        request.raw.wfile.write(b"event: gaze\ndata: " + payload + b"\n\n")
        request.raw.wfile.flush()
        delay = 0.033 if snap.get("running") else 0.75
        if server._events_stop.wait(delay):
            break
