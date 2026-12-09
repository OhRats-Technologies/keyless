"""Latest gaze sample shared by the router, the VLM clicker and overlays.

One producer (the gaze loop) writes three views of the newest frame: screen
coordinates, the embedding-aware VLM state, and face presence. Consumers read a
consistent tuple under a lock instead of racing the loop.
"""

from __future__ import annotations

import threading

import numpy as np

from keyless.gaze import GazeFrame
from keyless.gaze.channel import FLAG_FACE_DETECTED
from keyless.platform.base import DisplayLayout
from keyless.platform.router import monitor_at_point


class GazeHub:
    def __init__(self, layout: DisplayLayout) -> None:
        self._layout = layout
        self._bridge = None
        self._lock = threading.Lock()
        self._gaze: tuple[float, float] | None = None
        self._vlm_state: tuple[float, float, np.ndarray | None] | None = None
        self._attending = False
        self._listeners: list = []

    def attach_bridge(self, bridge: object | None) -> None:
        self._bridge = bridge

    def add_frame_listener(self, cb) -> None:
        with self._lock:
            if cb not in self._listeners:
                self._listeners.append(cb)

    def remove_frame_listener(self, cb) -> None:
        with self._lock:
            if cb in self._listeners:
                self._listeners.remove(cb)

    def on_frame(self, frame: GazeFrame) -> None:
        with self._lock:
            self._gaze = (frame.x, frame.y)
            self._vlm_state = (frame.x, frame.y, frame.feat)
            self._attending = bool(frame.flags & FLAG_FACE_DETECTED)
            listeners = list(self._listeners)
        for cb in listeners:
            try:
                cb(frame)
            except Exception:
                pass
        bridge = self._bridge
        if bridge is None or not getattr(bridge, "is_connected", False):
            return
        mon = monitor_at_point(self._layout, frame.x, frame.y)
        bridge.broadcast_gaze(  # type: ignore[attr-defined]
            frame.x,
            frame.y,
            mon_x=mon.x,
            mon_y=mon.y,
            mon_w=mon.width,
            mon_h=mon.height,
        )

    def gaze(self) -> tuple[float, float] | None:
        with self._lock:
            return self._gaze

    def vlm_state(self) -> tuple[float, float, np.ndarray | None] | None:
        with self._lock:
            return self._vlm_state

    def is_user_attending(self) -> bool:
        with self._lock:
            return self._attending

    def current_xy(self) -> tuple[float, float]:
        """Newest gaze, or the primary monitor's centre before the first frame."""
        state = self.vlm_state()
        if state is not None:
            return float(state[0]), float(state[1])
        gaze = self.gaze()
        if gaze is not None:
            return float(gaze[0]), float(gaze[1])
        mon = self._layout.primary
        return float(mon.x + mon.width * 0.5), float(mon.y + mon.height * 0.5)
