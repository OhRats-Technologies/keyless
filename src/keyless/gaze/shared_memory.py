"""Adapter for the POSIX shared-memory gaze and face-pose channels.

The gaze channel is intentionally model-agnostic: a model process publishes
``(x, y, flags, timestamp)`` and the daemon consumes it. When the publisher also
exposes ``keyless_face_v1``, head pose and per-eye blink scores are attached to
each :class:`GazeFrame` for Silent Mode without changing the frozen gaze layout.
"""

from __future__ import annotations

import time

from keyless.gaze.channel import (
    FACE_SHM_NAME,
    SHM_NAME,
    SharedFaceReader,
    SharedGazeReader,
)
from keyless.gaze.types import GazeFrame


class SharedMemoryGazeSource:
    """Read gaze frames (and optional face pose/blink sidecar) from POSIX shared memory."""

    def __init__(
        self,
        shm_name: str = SHM_NAME,
        face_shm_name: str = FACE_SHM_NAME,
    ) -> None:
        self._reader = SharedGazeReader(shm_name=shm_name)
        self._face_shm_name = face_shm_name
        self._face_reader: SharedFaceReader | None = None
        self._last_face_probe = 0.0

    def _read_face(self):
        if self._face_reader is None:
            now = time.monotonic()
            if (now - self._last_face_probe) < 1.0:
                return None
            self._last_face_probe = now
            try:
                self._face_reader = SharedFaceReader(shm_name=self._face_shm_name)
            except FileNotFoundError:
                return None
        try:
            return self._face_reader.read()
        except Exception:
            return None

    def read(self) -> GazeFrame | None:
        state = self._reader.read()
        if state is None:
            return None
        face = self._read_face()
        if face is not None and abs(state.timestamp_ns - face.timestamp_ns) <= 600_000_000:
            return GazeFrame(
                x=state.x,
                y=state.y,
                ts=state.timestamp_ns / 1e9,
                flags=state.flags,
                yaw_deg=face.yaw_deg,
                pitch_deg=face.pitch_deg,
                roll_deg=face.roll_deg,
                blink_left=face.blink_left,
                blink_right=face.blink_right,
            )
        return GazeFrame(
            x=state.x,
            y=state.y,
            ts=state.timestamp_ns / 1e9,
            flags=state.flags,
        )

    def close(self) -> None:
        if self._face_reader is not None:
            try:
                self._face_reader.close()
            except Exception:
                pass
            self._face_reader = None
        self._reader.close()
