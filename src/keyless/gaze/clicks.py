"""Passive click adaptation: pair a physical click with the fixation around it.

The mouse is a teacher. A click is only a label if the user was looking at it
just before pressing; an eye already moving away is not evidence. This module
owns the OS click listener, the recent-frame buffer and the fixation window.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections import deque
from collections.abc import Callable
from typing import Protocol

import numpy as np

from keyless.gaze.estimator import MonocularGazeEstimator

logger = logging.getLogger(__name__)


class ClickObserver(Protocol):
    unavailable_reason: str

    def start(self) -> bool: ...

    def stop(self) -> None: ...

# Frames this close to the click are candidates for its fixation label.
LOOK_BACK_S = 0.35
LOOK_AHEAD_S = 0.10
MIN_FIXATION_FRAMES = 3


def fixation_feature(
    frames: list[tuple[float, np.ndarray, bool]],
    estimator: MonocularGazeEstimator,
    t_click: float,
) -> np.ndarray | None:
    """Median feature of the stable fixation around the click, or None.

    People look at a control before and while clicking it, but their eyes may
    already leave as the button goes down. We take the most recent stable run
    of open-eye frames in ``[t_click - LOOK_BACK_S, t_click + LOOK_AHEAD_S]``;
    if the eye was moving throughout, there is no label.
    """
    recent = [r for r in frames if t_click - LOOK_BACK_S <= r[0] <= t_click + LOOK_AHEAD_S]
    open_eye = [(t, f) for t, f, blink in recent if not blink]
    if len(open_eye) < MIN_FIXATION_FRAMES:
        return None
    angles = np.array([estimator.angles(f) for _, f in open_eye])
    tol = math.radians(max(1.2, 2.5 * estimator.precision_deg))
    best: tuple[int, int] | None = None
    start = 0
    for end in range(1, len(open_eye) + 1):
        # Shrink the window from the left until it is a fixation.
        while start < end - 1:
            seg = angles[start:end]
            if float(np.max(np.linalg.norm(seg - np.median(seg, axis=0), axis=1))) <= tol:
                break
            start += 1
        if end - start >= MIN_FIXATION_FRAMES and (
            best is None or end - start >= best[1] - best[0] - 1
        ):
            best = (start, end)
    if best is None:
        return None
    feats = np.array([f for _, f in open_eye[best[0]:best[1]]])
    return np.median(feats, axis=0)


def start_click_observer(on_click: Callable[[float, float], None]) -> tuple[ClickObserver | None, str]:
    """Create and start the host's passive click listener.

    Returns ``(observer, reason)``; ``reason`` is empty on success and explains
    the unavailable permission/backend otherwise.
    """
    from keyless.platform.router import current_host

    host = current_host()
    if host == "linux":
        from keyless.gaze.recorder import LinuxClickObserver

        observer: ClickObserver = LinuxClickObserver(on_click)
    elif host == "macos":
        from keyless.platform.macos.clicks import MacClickObserver

        observer = MacClickObserver(on_click)
    else:
        return None, f"no click listener for {host}"
    if observer.start():
        return observer, ""
    reason = str(observer.unavailable_reason)
    logger.info("Passive click adaptation unavailable (%s); running prior-only.", reason)
    return None, reason


class ClickAdapter:
    """Queue physical clicks and turn the stable fixation into a learner label."""

    def __init__(
        self,
        estimator: Callable[[], MonocularGazeEstimator],
        *,
        persist_rig: Callable[[int], None] | None = None,
    ) -> None:
        self._estimator = estimator
        self._persist_rig = persist_rig
        self._lock = threading.Lock()
        self._recent: deque[tuple[float, np.ndarray, bool]] = deque(maxlen=120)
        self._observer: ClickObserver | None = None
        self.clicks_captured = 0
        self.clicks_adapted = 0
        self.reason = ""

    @property
    def running(self) -> bool:
        return self._observer is not None

    def observe_frame(self, t_mono: float, feat: np.ndarray, blinking: bool) -> None:
        with self._lock:
            self._recent.append((t_mono, feat, blinking))

    def start(self) -> bool:
        """(Re)start the passive listener; safe to call after a permission grant."""
        if self._observer is not None:
            return True
        observer, reason = start_click_observer(self.on_click)
        self.reason = reason
        self._observer = observer
        return observer is not None

    def stop(self) -> None:
        observer, self._observer = self._observer, None
        if observer is not None:
            try:
                observer.stop()
            except Exception:
                logger.warning("Click observer did not stop cleanly", exc_info=True)

    def on_click(self, x: float, y: float, *, t_click: float | None = None) -> bool:
        """Queue a click for pairing ~150 ms later, when both sides exist."""
        with self._lock:
            self.clicks_captured += 1
        t_c = time.monotonic() if t_click is None else float(t_click)
        timer = threading.Timer(0.15, self.pair_now, args=(float(x), float(y), t_c))
        timer.daemon = True
        timer.start()
        return True

    def pair_now(self, x: float, y: float, t_c: float) -> bool:
        with self._lock:
            frames = list(self._recent)
        estimator = self._estimator()
        feat = fixation_feature(frames, estimator, t_c)
        if feat is None:
            return False
        before = estimator.sample_count
        count = estimator.add_click(feat, x, y, t=t_c)
        if count == before and estimator.sample_count == before:
            return False
        if self._persist_rig is not None:
            self._persist_rig(count)
        self.clicks_adapted += 1
        return True


__all__ = ["ClickAdapter", "fixation_feature", "start_click_observer"]
