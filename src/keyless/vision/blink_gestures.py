"""Deliberate blink gesture classifier and gaze dwell tracker for silent public mode."""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum


class BlinkGesture(str, Enum):
    """High-level silent intent gestures mapped from deliberate eye blinks."""

    YES = "yes"
    RECONSIDER = "reconsider"
    NAVIGATE = "navigate"


@dataclass(frozen=True)
class BlinkEvent:
    """A classified intentional blink gesture."""

    gesture: BlinkGesture
    timestamp_s: float
    duration_s: float
    blink_count: int = 1
    gaze_xy: tuple[float, float] | None = None


@dataclass(frozen=True)
class BlinkGestureConfig:
    """Timing and hysteresis thresholds for distinguishing intentional blinks from natural ones."""

    close_threshold: float = 0.55
    open_threshold: float = 0.35
    require_both_eyes: bool = True
    double_blink_min_ms: float = 110.0
    yes_min_ms: float = 320.0
    yes_max_ms: float = 750.0
    navigate_min_ms: float = 800.0
    navigate_max_ms: float = 2200.0
    double_blink_gap_ms: float = 480.0
    cooldown_ms: float = 550.0
    face_lost_reset_ms: float = 250.0


@dataclass
class _PendingBlink:
    end_t: float
    duration_s: float
    gaze_xy: tuple[float, float] | None
    is_yes_candidate: bool


class BlinkGestureDetector:
    """Hysteresis state machine turning 30Hz/60Hz blink scores into YES/RECONSIDER/NAVIGATE.

    Mapping (bilateral by default so gestures look natural in public):
    - Spontaneous blink (< yes_min_ms, single): ignored.
    - Deliberate blink (yes_min_ms .. yes_max_ms, single): YES (confirm / execute).
    - Double blink (two closures within double_blink_gap_ms): RECONSIDER (reject & retry).
    - Extended blink (navigate_min_ms .. navigate_max_ms): NAVIGATE (scroll/tabs/links/windows).
    - Prolonged closure (> navigate_max_ms): ignored (resting eyes / looking away).
    """

    def __init__(self, config: BlinkGestureConfig | None = None) -> None:
        self.config = config or BlinkGestureConfig()
        self._is_closed = False
        self._closed_since = 0.0
        self._closed_gaze: tuple[float, float] | None = None
        self._pending: _PendingBlink | None = None
        self._cooldown_until = 0.0
        self._face_lost_since: float | None = None

    def reset(self) -> None:
        self._is_closed = False
        self._closed_since = 0.0
        self._closed_gaze = None
        self._pending = None
        self._face_lost_since = None

    def _effective_score(self, blink_left: float, blink_right: float) -> float:
        if self.config.require_both_eyes:
            return min(float(blink_left), float(blink_right))
        return max(float(blink_left), float(blink_right))

    def poll(self, t_sec: float) -> BlinkEvent | None:
        """Flush a pending single deliberate blink once the double-blink window expires."""
        if self._pending is None or self._is_closed:
            return None
        gap_s = self.config.double_blink_gap_ms / 1000.0
        if (t_sec - self._pending.end_t) <= gap_s:
            return None
        pending = self._pending
        self._pending = None
        if pending.is_yes_candidate and t_sec >= self._cooldown_until:
            self._cooldown_until = t_sec + (self.config.cooldown_ms / 1000.0)
            return BlinkEvent(
                gesture=BlinkGesture.YES,
                timestamp_s=t_sec,
                duration_s=pending.duration_s,
                blink_count=1,
                gaze_xy=pending.gaze_xy,
            )
        return None

    def update(
        self,
        blink_left: float,
        blink_right: float,
        t_sec: float,
        *,
        face_detected: bool = True,
        gaze_xy: tuple[float, float] | None = None,
    ) -> BlinkEvent | None:
        """Feed one vision frame and return a BlinkEvent if a gesture just completed."""
        if not face_detected:
            if self._face_lost_since is None:
                self._face_lost_since = t_sec
            elif (t_sec - self._face_lost_since) * 1000.0 >= self.config.face_lost_reset_ms:
                self.reset()
            return None
        self._face_lost_since = None

        score = self._effective_score(blink_left, blink_right)

        if not self._is_closed:
            if score >= self.config.close_threshold:
                self._is_closed = True
                self._closed_since = t_sec
                self._closed_gaze = gaze_xy
                return None
            return self.poll(t_sec)

        # Currently closed: wait for hysteresis exit
        if score > self.config.open_threshold:
            return None

        self._is_closed = False
        dur_s = max(0.0, t_sec - self._closed_since)
        dur_ms = dur_s * 1000.0
        gaze = self._closed_gaze if self._closed_gaze is not None else gaze_xy
        self._closed_gaze = None

        if t_sec < self._cooldown_until:
            self._pending = None
            return None

        # Extended blink -> NAVIGATE
        if self.config.navigate_min_ms <= dur_ms <= self.config.navigate_max_ms:
            self._pending = None
            self._cooldown_until = t_sec + (self.config.cooldown_ms / 1000.0)
            return BlinkEvent(
                gesture=BlinkGesture.NAVIGATE,
                timestamp_s=t_sec,
                duration_s=dur_s,
                blink_count=1,
                gaze_xy=gaze,
            )

        # Resting eyes / prolonged occlusion -> ignore
        if dur_ms > self.config.navigate_max_ms:
            self._pending = None
            return None

        # Second blink inside the double-blink window -> RECONSIDER
        if self._pending is not None:
            gap_ms = (self._closed_since - self._pending.end_t) * 1000.0
            if (
                0.0 <= gap_ms <= self.config.double_blink_gap_ms
                and self.config.double_blink_min_ms <= dur_ms <= self.config.yes_max_ms
            ):
                prior_gaze = self._pending.gaze_xy or gaze
                self._pending = None
                self._cooldown_until = t_sec + (self.config.cooldown_ms / 1000.0)
                return BlinkEvent(
                    gesture=BlinkGesture.RECONSIDER,
                    timestamp_s=t_sec,
                    duration_s=dur_s,
                    blink_count=2,
                    gaze_xy=prior_gaze,
                )
            self._pending = None

        # First blink candidate
        if self.config.yes_min_ms <= dur_ms <= self.config.yes_max_ms:
            self._pending = _PendingBlink(
                end_t=t_sec,
                duration_s=dur_s,
                gaze_xy=gaze,
                is_yes_candidate=True,
            )
            return None

        if self.config.double_blink_min_ms <= dur_ms < self.config.yes_min_ms:
            # Quick blink: never triggers YES alone, only pairs into a double-blink RECONSIDER
            self._pending = _PendingBlink(
                end_t=t_sec,
                duration_s=dur_s,
                gaze_xy=gaze,
                is_yes_candidate=False,
            )
            return None

        return None


class GazeDwellTracker:
    """Detects steady gaze fixation on a new screen region to auto-refresh silent proposals."""

    def __init__(
        self,
        dwell_ms: float = 1100.0,
        radius_px: float = 95.0,
        shift_px: float = 140.0,
        cooldown_ms: float = 1800.0,
    ) -> None:
        self.dwell_s = max(0.0, float(dwell_ms) / 1000.0)
        self.radius_px = float(radius_px)
        self.shift_px = float(shift_px)
        self.cooldown_s = max(0.0, float(cooldown_ms) / 1000.0)

        self._anchor: tuple[float, float] | None = None
        self._anchor_since: float = 0.0
        self._last_emitted_xy: tuple[float, float] | None = None
        self._last_emitted_t: float = -1e9

    def reset(self) -> None:
        self._anchor = None
        self._anchor_since = 0.0

    def note_emitted(self, gaze_xy: tuple[float, float], t_sec: float) -> None:
        self._last_emitted_xy = gaze_xy
        self._last_emitted_t = t_sec

    def update(
        self,
        gaze_xy: tuple[float, float] | None,
        t_sec: float,
        *,
        face_detected: bool = True,
        is_blinking: bool = False,
    ) -> tuple[float, float] | None:
        """Return `(x, y)` once gaze settles on a new region for `dwell_ms`."""
        if self.dwell_s <= 0.0 or not face_detected or gaze_xy is None:
            self.reset()
            return None
        if is_blinking:
            return None

        gx, gy = float(gaze_xy[0]), float(gaze_xy[1])
        if self._anchor is None:
            self._anchor = (gx, gy)
            self._anchor_since = t_sec
            return None

        if math.hypot(gx - self._anchor[0], gy - self._anchor[1]) > self.radius_px:
            self._anchor = (gx, gy)
            self._anchor_since = t_sec
            return None

        if (t_sec - self._anchor_since) < self.dwell_s:
            return None
        if (t_sec - self._last_emitted_t) < self.cooldown_s:
            return None
        if self._last_emitted_xy is not None:
            if math.hypot(gx - self._last_emitted_xy[0], gy - self._last_emitted_xy[1]) < self.shift_px:
                return None

        emitted = (gx, gy)
        self._last_emitted_xy = emitted
        self._last_emitted_t = t_sec
        self._anchor_since = t_sec
        return emitted
