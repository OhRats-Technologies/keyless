"""The control-plane route table, as data.

Every HTTP route the engine serves is one entry here. Handlers are grouped by
resource in :mod:`keyless.ipc.handlers`; the dispatcher only matches and calls.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from keyless.ipc.handlers import (
    config,
    gaze,
    history,
    llm,
    models,
    permissions,
    sessions,
    setup,
    static,
    streams,
    system,
    ui,
)
from keyless.ipc.http import Request, Response

Handler = Callable[[Request], "Response | dict[str, object] | None"]


@dataclass(frozen=True)
class Route:
    method: str
    path: str
    handler: Handler
    prefix: bool = False
    _segments: tuple[str, ...] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_segments", _split(self.path))

    def match(self, method: str, path: str) -> dict[str, str] | None:
        if method != self.method:
            return None
        if self.prefix:
            if not path.startswith(self.path):
                return None
            return {"rest": path[len(self.path) :]}
        parts = _split(path)
        if len(parts) != len(self._segments):
            return None
        params: dict[str, str] = {}
        for pattern, actual in zip(self._segments, parts):
            if pattern.startswith("{") and pattern.endswith("}"):
                params[pattern[1:-1]] = actual
            elif pattern != actual:
                return None
        return params


def _split(path: str) -> tuple[str, ...]:
    stripped = path.strip("/")
    return tuple(stripped.split("/")) if stripped else ()


ROUTES: tuple[Route, ...] = (
    Route("GET", "/v1/status", system.status),
    Route("GET", "/v1/capabilities", system.capabilities),
    Route("GET", "/v1/doctor", system.doctor),
    Route("GET", "/v1/runtime", system.runtime),
    Route("GET", "/v1/commands", system.commands),
    Route("POST", "/v1/start", system.start),
    Route("POST", "/v1/pause", system.pause),
    Route("POST", "/v1/app/restart", system.app_restart),
    Route("GET", "/v1/audio/devices", system.audio_devices),
    Route("GET", "/v1/cameras/devices", system.camera_devices),
    Route("GET", "/v1/config", config.get_config),
    Route("GET", "/v1/config/schema", config.get_schema),
    Route("POST", "/v1/config", config.post_config),
    Route("GET", "/v1/history", history.get_history),
    Route("POST", "/v1/history/clear", history.clear_history),
    Route("GET", "/v1/ui/state", ui.get_ui_state),
    Route("POST", "/v1/ui/action", ui.post_ui_action),
    Route("GET", "/v1/setup", setup.get_setup),
    Route("POST", "/v1/setup", setup.post_setup),
    Route("POST", "/v1/calibrate", setup.post_calibrate),
    Route("GET", "/v1/models", models.get_models),
    Route("POST", "/v1/models/download", models.post_download),
    Route("POST", "/v1/models/cancel", models.post_cancel),
    Route("GET", "/v1/permissions/setup", permissions.get_permissions_setup),
    Route("POST", "/v1/permissions/setup/request", permissions.post_permission_request),
    Route("POST", "/v1/permissions/input", permissions.post_input_permission),
    Route("GET", "/v1/events", streams.serve_events),
    Route("GET", "/v1/voice/stream", streams.serve_voice),
    Route("GET", "/v1/gaze/stream", streams.serve_gaze),
    Route("GET", "/v1/calibration/stream", streams.serve_calibration),
    Route("GET", "/v1/gaze/status", gaze.gaze_status),
    Route("POST", "/v1/gaze/start", gaze.gaze_start),
    Route("POST", "/v1/gaze/stop", gaze.gaze_stop),
    Route("POST", "/v1/gaze/reset", gaze.gaze_reset),
    Route("POST", "/v1/gaze/undo", gaze.gaze_undo),
    Route("POST", "/v1/gaze/overlay", gaze.gaze_overlay),
    Route("POST", "/v1/gaze/display-mode", gaze.gaze_display_mode),
    Route("POST", "/v1/gaze/dev-border", gaze.gaze_dev_border),
    Route("GET", "/v1/displays/rig", gaze.get_display_rig),
    Route("POST", "/v1/displays/rig", gaze.save_display_rig),
    Route("POST", "/v1/displays/rig/preset", gaze.apply_rig_preset),
    Route("GET", "/v1/calibration", gaze.calibration_status),
    Route("POST", "/v1/calibration/start", gaze.calibration_start),
    Route("POST", "/v1/calibration/viewport", gaze.calibration_viewport),
    Route("POST", "/v1/calibration/cancel", gaze.calibration_cancel),
    Route("POST", "/v1/calibration/forget", gaze.calibration_forget),
    Route("GET", "/v1/llm/providers", llm.providers),
    Route("POST", "/v1/llm/select", llm.select_provider),
    Route("GET", "/v1/llm/options", llm.provider_options),
    Route("POST", "/v1/llm/configure", llm.configure),
    # sessions: exact routes before the parameterised ones
    Route("GET", "/v1/sessions", sessions.list_sessions),
    Route("GET", "/v1/sessions/recall", sessions.recall_summary),
    Route("POST", "/v1/sessions/sample", sessions.sample_session),
    Route("POST", "/v1/sessions/record/start", sessions.start_recording),
    Route("POST", "/v1/sessions/record/stop", sessions.stop_recording),
    Route("POST", "/v1/sessions/export", sessions.export_split),
    Route("GET", "/v1/sessions/{session_id}", sessions.get_session),
    Route("DELETE", "/v1/sessions/{session_id}", sessions.remove_session),
    Route("GET", "/v1/sessions/{session_id}/blobs/{name}", sessions.read_blob),
    Route("PATCH", "/v1/sessions/{session_id}/events/{index}", sessions.patch_event),
    Route("DELETE", "/v1/sessions/{session_id}/events/{index}", sessions.remove_event),
    Route("GET", "/", static.index),
    Route("GET", "/assets/", static.asset, prefix=True),
)


def find_route(method: str, path: str) -> tuple[Route, dict[str, str]] | None:
    for route in ROUTES:
        params = route.match(method, path)
        if params is not None:
            return route, params
    return None
