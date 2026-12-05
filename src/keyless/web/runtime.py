"""Backend service layer backing the unified Keyless HTTP web UI.

The manager is assembled from one mixin per responsibility: live gaze,
recording, warm-up, sessions, display rig, language-model settings and host
probes. ``ControlServer`` owns a single instance behind its routes.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from keyless.config.paths import AppPaths
from keyless.web.gaze import GazeMixin
from keyless.web.host import HostMixin, manual_input_command
from keyless.web.llm import LlmMixin
from keyless.web.recording import RecordingMixin
from keyless.web.rig import RigMixin
from keyless.web.sessions import SessionsMixin
from keyless.web.warmup import WarmupMixin

__all__ = ["WebGazeManager", "manual_input_command"]


class WebGazeManager(
    GazeMixin,
    RecordingMixin,
    WarmupMixin,
    SessionsMixin,
    RigMixin,
    LlmMixin,
    HostMixin,
):
    """Owns live monocular gaze publishing and session recording for the web UI."""

    def __init__(self, paths: AppPaths) -> None:
        self.paths = paths
        self._lock = threading.Lock()
        self._publisher: Any = None
        self._recorder: Any = None
        self._click_observer: Any = None
        self._last_error: str = ""
        # TTL caches to keep SSE streaming strictly zero-I/O
        self._cache_ts: float = 0.0
        self._cached_env: Any = None
        self._cached_cameras: list[dict[str, Any]] = []
        self._cached_layout: Any = None
        self._rig_version: int = 1
        self._llm_options_cache: dict[str, dict[str, Any]] = {}
        # One probe per preset at a time: concurrent option requests wait for
        # the in-flight probe instead of each starting their own agent spawn.
        self._llm_options_locks: dict[str, threading.Lock] = {}
        self._calibration: Any = None

    @property
    def sessions_dir(self) -> Path:
        return self.paths.data_dir / "sessions"

    def shutdown(self) -> None:
        with self._lock:
            sess = self._calibration
        if sess is not None:
            sess.cancel()
        self.stop_recording()
        self.stop_gaze()
