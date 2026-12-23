"""Live agent output debug endpoints: reasoning thoughts, tool calls, and assistant state."""

from __future__ import annotations

import json
import threading
import time
from collections import deque
from typing import TYPE_CHECKING, Any

from keyless.config.schema import AppConfig
from keyless.ipc.handlers.streams import _open_sse, _with_slot
from keyless.ipc.http import Request
from keyless.ipc.transcript import (
    assistant_path_for,
    clear_debug_events,
    debug_events_path_for,
    read_assistant_state,
    read_debug_events,
    read_transcript,
)
from keyless.models.providers.selection import text_selection
from keyless.models.providers.water import detect_gpu_acceleration, probe_water_health
from keyless.models.reasoning import TAP, TOOLS, Thought, ToolCall

if TYPE_CHECKING:
    from keyless.ipc.control import ControlServer


class _AgentDebugLog:
    """Thread-safe ring buffer subscribed to process-wide reasoning and tool taps."""

    def __init__(self, maxlen: int = 200) -> None:
        self._lock = threading.Lock()
        self._entries: deque[dict[str, Any]] = deque(maxlen=maxlen)
        self._seq = 0
        self._subscribed = False

    def ensure_subscribed(self) -> None:
        with self._lock:
            if self._subscribed:
                return
            self._subscribed = True
        TAP.subscribe(self._on_thought)
        TOOLS.subscribe(self._on_tool_call)

    def _on_thought(self, thought: Thought) -> None:
        with self._lock:
            self._seq += 1
            entry: dict[str, Any] = {
                "seq": self._seq,
                "kind": "thought",
                "timestamp_s": round(time.time(), 3),
                "stream_id": thought.stream_id,
                "model": thought.model,
                "text": thought.text,
                "done": thought.done,
                "seconds": round(thought.seconds, 3),
            }
            # Replace in-place while the same reasoning stream is still growing.
            for idx in range(len(self._entries) - 1, -1, -1):
                prev = self._entries[idx]
                if prev.get("kind") == "thought" and prev.get("stream_id") == thought.stream_id:
                    self._entries[idx] = entry
                    return
            self._entries.append(entry)

    def _on_tool_call(self, call: ToolCall) -> None:
        with self._lock:
            self._seq += 1
            self._entries.append(
                {
                    "seq": self._seq,
                    "kind": "tool",
                    "timestamp_s": round(time.time(), 3),
                    "n": call.n,
                    "tool": call.tool,
                    "target": call.target,
                    "outcome": call.outcome,
                    "ok": call.ok,
                    "thought": call.thought,
                    "model": call.model,
                    "think_s": round(call.think_s, 3),
                    "run_s": round(call.run_s, 3),
                }
            )

    def snapshot(self, limit: int = 100) -> tuple[int, list[dict[str, Any]]]:
        self.ensure_subscribed()
        with self._lock:
            items = list(self._entries)[-limit:]
            items.reverse()
            return self._seq, items

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._seq += 1


_DEBUG_LOG = _AgentDebugLog()
_GPU_CACHE: dict[str, Any] | None = None


def _gpu_info() -> dict[str, Any]:
    global _GPU_CACHE
    if _GPU_CACHE is None:
        _GPU_CACHE = detect_gpu_acceleration()
    return dict(_GPU_CACHE)


def build_agent_debug_snapshot(server: "ControlServer", *, limit: int = 100) -> dict[str, object]:
    """Assemble live agent output state for the Debug view and SSE stream."""
    _DEBUG_LOG.ensure_subscribed()
    cfg = AppConfig.load(server.paths.settings_path)
    status = server.controller.status
    transcript_path = server.paths.transcript_path
    transcript = read_transcript(transcript_path)
    assistant = read_assistant_state(assistant_path_for(transcript_path))
    water_health = probe_water_health(cfg.water_url, timeout=0.12)
    log_seq, mem_events = _DEBUG_LOG.snapshot(limit=limit)
    file_events = read_debug_events(debug_events_path_for(transcript_path), limit=limit)
    events = (file_events + mem_events)[:limit]
    actions = server.history.recent(limit)
    sel = text_selection(cfg)

    return {
        "log_seq": log_seq + len(file_events),
        "status": {"state": status.state.value, "detail": status.detail},
        "active_provider": type(sel).__name__.removesuffix("Selection").lower(),
        "active_model": getattr(sel, "model", "") or "",
        "gpu": _gpu_info(),
        "water": (
            {
                "reachable": True,
                "url": cfg.water_url,
                "loaded_model": water_health.get("loaded_model") or cfg.water_model,
                "vision": bool(water_health.get("vision", False)),
                "decode_backend": water_health.get("decode_backend") or "",
            }
            if water_health is not None
            else {
                "reachable": False,
                "url": cfg.water_url,
                "loaded_model": cfg.water_model,
                "vision": False,
                "decode_backend": "",
            }
        ),
        "transcript": (
            {
                "text": transcript.text,
                "final": transcript.final,
                "seq": transcript.seq,
                "source": transcript.source,
                "age_s": round(transcript.age_s, 2),
            }
            if transcript is not None
            else None
        ),
        "assistant": assistant.as_dict() if assistant is not None else None,
        "events": events,
        "actions": actions,
    }


def get_agent_debug(request: Request) -> dict[str, object]:
    raw = request.query.get("limit", "100")
    try:
        limit = max(1, min(200, int(raw)))
    except ValueError:
        limit = 100
    return build_agent_debug_snapshot(request.server, limit=limit)


def clear_agent_debug(request: Request) -> dict[str, object]:
    _DEBUG_LOG.clear()
    clear_debug_events(debug_events_path_for(request.server.paths.transcript_path))
    return {"ok": True, **build_agent_debug_snapshot(request.server, limit=100)}


def serve_debug_stream(request: Request) -> dict[str, object] | None:
    return _with_slot(
        request,
        "Too many concurrent debug streams.",
        lambda: _debug_loop(request),
    )


def _debug_loop(request: Request) -> None:
    server = request.server
    _open_sse(request)
    last_key: tuple[object, ...] | None = None
    idle = 0
    while not server._events_stop.is_set():
        snap = build_agent_debug_snapshot(server, limit=80)
        asst = snap.get("assistant")
        tr = snap.get("transcript")
        acts = snap.get("actions")
        first_act = acts[0] if isinstance(acts, list) and acts else None
        key = (
            snap.get("log_seq"),
            asst.get("seq") if isinstance(asst, dict) else 0,
            tr.get("seq") if isinstance(tr, dict) else 0,
            first_act.get("id") if isinstance(first_act, dict) else None,
            snap.get("status"),
            snap.get("water"),
        )
        idle += 1
        if key != last_key or idle >= 25:
            payload = json.dumps(snap, separators=(",", ":"), default=str).encode()
            request.raw.wfile.write(b"event: debug\ndata: " + payload + b"\n\n")
            request.raw.wfile.flush()
            last_key, idle = key, 0
        if server._events_stop.wait(0.2):
            break
