"""Deliberate long-blink, head-angle (L/R/U/D), and gaze-dwell detectors for silent public mode."""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from enum import Enum


class BlinkGesture(str, Enum):
    """High-level silent intent gestures from long blinks and subtle head angles."""

    YES = "yes"
    RECONSIDER = "reconsider"
    NAVIGATE = "navigate"
    SCROLL_UP = "scroll_up"
    SCROLL_DOWN = "scroll_down"


SilentGesture = BlinkGesture


@dataclass(frozen=True)
class BlinkEvent:
    """A classified intentional silent gesture (from a long blink or head angle flick)."""

    gesture: BlinkGesture
    timestamp_s: float
    duration_s: float
    blink_count: int = 1
    gaze_xy: tuple[float, float] | None = None
    source: str = "blink"  # "blink" | "head"
    direction: str = ""  # "", "left", "right", "up", "down"
    peak_deg: float = 0.0


@dataclass(frozen=True)
class BlinkGestureConfig:
    """Timing and hysteresis thresholds for deliberate long blinks.

    Double-blink is disabled by default so tired/frequent natural blinking never causes
    false triggers; head-left/head-right handle Reconsider and Navigate instead.
    """

    close_threshold: float = 0.45
    open_threshold: float = 0.25
    require_both_eyes: bool = True
    enable_double_blink: bool = False
    double_blink_min_ms: float = 100.0
    yes_min_ms: float = 260.0
    yes_max_ms: float = 1400.0
    navigate_min_ms: float = 1450.0
    navigate_max_ms: float = 2500.0
    double_blink_gap_ms: float = 480.0
    cooldown_ms: float = 480.0
    face_lost_reset_ms: float = 250.0
    debounce_frames: int = 2


@dataclass
class _PendingBlink:
    end_t: float
    duration_s: float
    gaze_xy: tuple[float, float] | None
    is_yes_candidate: bool


class BlinkGestureDetector:
    """Hysteresis state machine turning 30Hz/60Hz blink scores into YES (and optional fallbacks).

    Default (tired-eye safe) mapping with `enable_double_blink=False`:
    - Single-frame webcam glitches are filtered by `debounce_frames`.
    - Normal / rapid / tired blinks (< yes_min_ms): always ignored.
    - Long bilateral blink (yes_min_ms .. yes_max_ms): fires YES immediately on eye open.
    - Resting eyes / prolonged closure (> yes_max_ms when double-blink disabled): ignored.
    """

    def __init__(self, config: BlinkGestureConfig | None = None) -> None:
        self.config = config or BlinkGestureConfig()
        self._is_closed = False
        self._closed_since = 0.0
        self._closed_gaze: tuple[float, float] | None = None
        self._close_streak = 0
        self._close_candidate_t = 0.0
        self._close_candidate_gaze: tuple[float, float] | None = None
        self._open_streak = 0
        self._open_candidate_t = 0.0
        self._pending: _PendingBlink | None = None
        self._cooldown_until = 0.0
        self._face_lost_since: float | None = None

    @property
    def is_closed(self) -> bool:
        return self._is_closed

    def reset(self) -> None:
        self._is_closed = False
        self._closed_since = 0.0
        self._closed_gaze = None
        self._close_streak = 0
        self._open_streak = 0
        self._pending = None
        self._face_lost_since = None

    def _is_closed_sample(self, blink_left: float, blink_right: float) -> bool:
        left = float(blink_left)
        right = float(blink_right)
        if self.config.require_both_eyes:
            # Bilateral average handles off-axis camera asymmetry while requiring both eyes
            # to close past open_threshold so single-eye winks are still ignored.
            avg = 0.5 * (left + right)
            return avg >= self.config.close_threshold and min(left, right) >= self.config.open_threshold
        return max(left, right) >= self.config.close_threshold

    def _is_open_sample(self, blink_left: float, blink_right: float) -> bool:
        left = float(blink_left)
        right = float(blink_right)
        if self.config.require_both_eyes:
            return 0.5 * (left + right) <= self.config.open_threshold
        return max(left, right) <= self.config.open_threshold

    def poll(self, t_sec: float) -> BlinkEvent | None:
        """Flush a pending single deliberate blink when double-blink disambiguation is enabled."""
        if not self.config.enable_double_blink or self._pending is None or self._is_closed:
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
                source="blink",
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

        need = max(1, int(self.config.debounce_frames))

        if not self._is_closed:
            if self._is_closed_sample(blink_left, blink_right):
                if self._close_streak == 0:
                    self._close_candidate_t = t_sec
                    self._close_candidate_gaze = gaze_xy
                self._close_streak += 1
                if self._close_streak >= need:
                    self._is_closed = True
                    self._closed_since = self._close_candidate_t
                    self._closed_gaze = self._close_candidate_gaze
                    self._close_streak = 0
                    self._open_streak = 0
                return None
            self._close_streak = 0
            return self.poll(t_sec)

        # Currently closed: require `need` consecutive open frames to ignore 1-frame glitches
        if not self._is_open_sample(blink_left, blink_right):
            self._open_streak = 0
            return None

        if self._open_streak == 0:
            self._open_candidate_t = t_sec
        self._open_streak += 1
        if self._open_streak < need:
            return None

        self._is_closed = False
        self._open_streak = 0
        self._close_streak = 0
        end_t = self._open_candidate_t
        dur_s = max(0.0, end_t - self._closed_since)
        dur_ms = dur_s * 1000.0
        gaze = self._closed_gaze if self._closed_gaze is not None else gaze_xy
        self._closed_gaze = None

        if t_sec < self._cooldown_until:
            self._pending = None
            return None

        # Default tired-eye-safe mode: only a deliberate long blink triggers YES (immediately on open)
        if not self.config.enable_double_blink:
            self._pending = None
            if self.config.yes_min_ms <= dur_ms <= self.config.yes_max_ms:
                self._cooldown_until = t_sec + (self.config.cooldown_ms / 1000.0)
                return BlinkEvent(
                    gesture=BlinkGesture.YES,
                    timestamp_s=t_sec,
                    duration_s=dur_s,
                    blink_count=1,
                    gaze_xy=gaze,
                    source="blink",
                )
            return None

        # Optional legacy double-blink + extended-blink mode
        if self.config.navigate_min_ms <= dur_ms <= self.config.navigate_max_ms:
            self._pending = None
            self._cooldown_until = t_sec + (self.config.cooldown_ms / 1000.0)
            return BlinkEvent(
                gesture=BlinkGesture.NAVIGATE,
                timestamp_s=t_sec,
                duration_s=dur_s,
                blink_count=1,
                gaze_xy=gaze,
                source="blink",
            )

        if dur_ms > self.config.navigate_max_ms:
            self._pending = None
            return None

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
                    source="blink",
                )
            self._pending = None

        if self.config.yes_min_ms <= dur_ms <= self.config.yes_max_ms:
            self._pending = _PendingBlink(
                end_t=end_t,
                duration_s=dur_s,
                gaze_xy=gaze,
                is_yes_candidate=True,
            )
            return None

        if self.config.double_blink_min_ms <= dur_ms < self.config.yes_min_ms:
            self._pending = _PendingBlink(
                end_t=end_t,
                duration_s=dur_s,
                gaze_xy=gaze,
                is_yes_candidate=False,
            )
            return None

        return None


@dataclass(frozen=True)
class HeadGestureConfig:
    """Thresholds for subtle baseline-relative head flick gestures (Left/Right/Up/Down).

    Uses a 3-sample median spike filter to reject corrupt webcam frames and time-constant
    (`dt`-scaled) baseline tracking so 60Hz ticks never chase normal head turns.
    """

    yaw_threshold_deg: float = 7.5
    pitch_threshold_deg: float = 6.0
    return_ratio: float = 0.50
    axis_dominance: float = 1.15
    min_hold_ms: float = 60.0
    max_hold_ms: float = 1100.0
    cooldown_ms: float = 480.0
    baseline_tau_s: float = 6.0
    recenter_tau_s: float = 0.8
    neutral_band_ratio: float = 0.45
    median_window: int = 3
    face_lost_reset_ms: float = 250.0
    invert_yaw: bool = False
    invert_pitch: bool = False


_HEAD_DIR_TO_GESTURE: dict[str, BlinkGesture] = {
    "left": BlinkGesture.RECONSIDER,
    "right": BlinkGesture.NAVIGATE,
    "up": BlinkGesture.SCROLL_UP,
    "down": BlinkGesture.SCROLL_DOWN,
}


def _median(values: deque[float]) -> float:
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2 == 1:
        return ordered[mid]
    return 0.5 * (ordered[mid - 1] + ordered[mid])


class HeadGestureDetector:
    """Baseline-relative flick-and-return detector for Head Left / Right / Up / Down.

    Default mapping:
    - Head Left  -> RECONSIDER (cycle to next proposal / cancel confirmation)
    - Head Right -> NAVIGATE (enter / cycle navigation mode)
    - Head Up    -> SCROLL_UP
    - Head Down  -> SCROLL_DOWN
    """

    def __init__(self, config: HeadGestureConfig | None = None) -> None:
        self.config = config or HeadGestureConfig()
        win = max(1, int(self.config.median_window))
        self._yaw_buf: deque[float] = deque(maxlen=win)
        self._pitch_buf: deque[float] = deque(maxlen=win)
        self._base_yaw: float | None = None
        self._base_pitch: float | None = None
        self._last_t: float | None = None
        self._last_yaw: float | None = None
        self._last_pitch: float | None = None
        self._active_dir: str | None = None
        self._excursion_start_t: float = 0.0
        self._excursion_peak_deg: float = 0.0
        self._excursion_gaze: tuple[float, float] | None = None
        self._last_neutral_gaze: tuple[float, float] | None = None
        self._suppressed: bool = False
        self._cooldown_until: float = 0.0
        self._face_lost_since: float | None = None

    @property
    def is_active(self) -> bool:
        """True while the user's head is deflected in an ongoing flick."""
        return self._active_dir is not None

    @property
    def baseline_deg(self) -> tuple[float, float] | None:
        if self._base_yaw is None or self._base_pitch is None:
            return None
        return (self._base_yaw, self._base_pitch)

    def reset(self) -> None:
        self._active_dir = None
        self._excursion_start_t = 0.0
        self._excursion_peak_deg = 0.0
        self._excursion_gaze = None
        self._suppressed = False
        self._face_lost_since = None

    def recenter(self, yaw_deg: float, pitch_deg: float) -> None:
        self._yaw_buf.clear()
        self._pitch_buf.clear()
        self._base_yaw = float(yaw_deg)
        self._base_pitch = float(pitch_deg)
        self.reset()

    def _signed_deltas(self, yaw_deg: float, pitch_deg: float) -> tuple[float, float]:
        assert self._base_yaw is not None and self._base_pitch is not None
        dyaw = float(yaw_deg) - self._base_yaw
        dpitch = float(pitch_deg) - self._base_pitch
        if self.config.invert_yaw:
            dyaw = -dyaw
        if self.config.invert_pitch:
            dpitch = -dpitch
        return dyaw, dpitch

    def _classify_direction(self, dyaw: float, dpitch: float) -> tuple[str | None, float]:
        yaw_ratio = abs(dyaw) / max(1e-3, self.config.yaw_threshold_deg)
        pitch_ratio = abs(dpitch) / max(1e-3, self.config.pitch_threshold_deg)

        if yaw_ratio >= 1.0 and yaw_ratio >= pitch_ratio * self.config.axis_dominance:
            return ("left" if dyaw > 0.0 else "right"), abs(dyaw)
        if pitch_ratio >= 1.0 and pitch_ratio >= yaw_ratio * self.config.axis_dominance:
            return ("up" if dpitch > 0.0 else "down"), abs(dpitch)
        return None, 0.0

    def _axis_displacement(self, direction: str, dyaw: float, dpitch: float) -> tuple[float, float]:
        if direction == "left":
            return dyaw, self.config.yaw_threshold_deg
        if direction == "right":
            return -dyaw, self.config.yaw_threshold_deg
        if direction == "up":
            return dpitch, self.config.pitch_threshold_deg
        return -dpitch, self.config.pitch_threshold_deg

    @staticmethod
    def _exp_alpha(dt: float, tau_s: float) -> float:
        if dt <= 0.0 or tau_s <= 0.0:
            return 0.0
        return 1.0 - math.exp(-min(dt, 0.5) / tau_s)

    def update(
        self,
        yaw_deg: float,
        pitch_deg: float,
        t_sec: float,
        *,
        face_detected: bool = True,
        is_blinking: bool = False,
        gaze_xy: tuple[float, float] | None = None,
    ) -> BlinkEvent | None:
        """Feed one pose sample `(yaw_deg, pitch_deg)` and return a gesture event on flick return."""
        if not face_detected:
            if self._face_lost_since is None:
                self._face_lost_since = t_sec
            elif (t_sec - self._face_lost_since) * 1000.0 >= self.config.face_lost_reset_ms:
                self.reset()
            self._last_t = t_sec
            return None
        self._face_lost_since = None

        dt = 0.0 if self._last_t is None else max(0.0, t_sec - self._last_t)
        self._last_t = t_sec

        # Freeze pose transitions during blinks so eyelid/landmark jitter doesn't trigger head flicks
        if is_blinking:
            return None

        raw_yaw = float(yaw_deg)
        raw_pitch = float(pitch_deg)
        self._yaw_buf.append(raw_yaw)
        self._pitch_buf.append(raw_pitch)
        yaw = _median(self._yaw_buf)
        pitch = _median(self._pitch_buf)

        prev_yaw = self._last_yaw
        prev_pitch = self._last_pitch
        self._last_yaw = raw_yaw
        self._last_pitch = raw_pitch

        if self._base_yaw is None or self._base_pitch is None:
            self._base_yaw = yaw
            self._base_pitch = pitch
            if gaze_xy is not None:
                self._last_neutral_gaze = gaze_xy
            return None

        dyaw, dpitch = self._signed_deltas(yaw, pitch)

        # Sustained posture (> max_hold_ms): smoothly re-center baseline to the new posture
        if self._suppressed:
            a = self._exp_alpha(dt, self.config.recenter_tau_s)
            self._base_yaw = (1.0 - a) * self._base_yaw + a * yaw
            self._base_pitch = (1.0 - a) * self._base_pitch + a * pitch
            dyaw, dpitch = self._signed_deltas(yaw, pitch)
            if (
                abs(dyaw) <= self.config.yaw_threshold_deg * self.config.return_ratio
                and abs(dpitch) <= self.config.pitch_threshold_deg * self.config.return_ratio
            ):
                self._suppressed = False
                self._active_dir = None
            return None

        if self._active_dir is None:
            if t_sec < self._cooldown_until:
                return None

            direction, mag = self._classify_direction(dyaw, dpitch)
            if direction is not None:
                self._active_dir = direction
                self._excursion_start_t = t_sec
                self._excursion_peak_deg = mag
                self._excursion_gaze = self._last_neutral_gaze or gaze_xy
                return None

            # Gently track slow posture drift ONLY while steady inside the neutral band
            if (
                abs(dyaw) < self.config.yaw_threshold_deg * self.config.neutral_band_ratio
                and abs(dpitch) < self.config.pitch_threshold_deg * self.config.neutral_band_ratio
            ):
                a = self._exp_alpha(dt, self.config.baseline_tau_s)
                self._base_yaw = (1.0 - a) * self._base_yaw + a * yaw
                self._base_pitch = (1.0 - a) * self._base_pitch + a * pitch
                yaw_speed = abs(raw_yaw - prev_yaw) / dt if (prev_yaw is not None and dt > 1e-4) else 0.0
                pitch_speed = abs(raw_pitch - prev_pitch) / dt if (prev_pitch is not None and dt > 1e-4) else 0.0
                if gaze_xy is not None and yaw_speed < 12.0 and pitch_speed < 12.0:
                    self._last_neutral_gaze = gaze_xy
            return None

        # Active head excursion in progress
        disp, thresh = self._axis_displacement(self._active_dir, dyaw, dpitch)
        if disp > self._excursion_peak_deg:
            self._excursion_peak_deg = disp

        dur_s = max(0.0, t_sec - self._excursion_start_t)
        dur_ms = dur_s * 1000.0

        # Held too long -> treat as intentional posture change (e.g. second monitor), never fire
        if dur_ms > self.config.max_hold_ms:
            self._suppressed = True
            self._active_dir = None
            return None

        # Returned toward neutral -> complete the flick
        if disp <= thresh * self.config.return_ratio:
            direction = self._active_dir
            peak = self._excursion_peak_deg
            gaze = self._excursion_gaze or gaze_xy
            self._active_dir = None
            self._excursion_gaze = None
            if dur_ms >= self.config.min_hold_ms:
                self._cooldown_until = t_sec + (self.config.cooldown_ms / 1000.0)
                return BlinkEvent(
                    gesture=_HEAD_DIR_TO_GESTURE[direction],
                    timestamp_s=t_sec,
                    duration_s=dur_s,
                    blink_count=0,
                    gaze_xy=gaze,
                    source="head",
                    direction=direction,
                    peak_deg=peak,
                )

        return None


class GazeDwellTracker:
    """Detects steady gaze fixation on a new screen region to auto-refresh silent proposals.

    Ignores fixations inside `ignore_rect` (the bottom HUD card dead-zone) so reading
    the HUD proposal never clobbers the active suggestion.
    """

    def __init__(
        self,
        dwell_ms: float = 900.0,
        radius_px: float = 130.0,
        shift_px: float = 110.0,
        cooldown_ms: float = 1500.0,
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

    @staticmethod
    def _in_rect(gx: float, gy: float, rect: tuple[float, float, float, float]) -> bool:
        rx, ry, rw, rh = rect
        return rx <= gx <= (rx + rw) and ry <= gy <= (ry + rh)

    def update(
        self,
        gaze_xy: tuple[float, float] | None,
        t_sec: float,
        *,
        face_detected: bool = True,
        is_blinking: bool = False,
        ignore_rect: tuple[float, float, float, float] | None = None,
    ) -> tuple[float, float] | None:
        """Return `(x, y)` once gaze settles on a new region outside `ignore_rect` for `dwell_ms`."""
        if self.dwell_s <= 0.0 or not face_detected or gaze_xy is None:
            self.reset()
            return None
        if is_blinking:
            return None

        gx, gy = float(gaze_xy[0]), float(gaze_xy[1])
        if ignore_rect is not None and self._in_rect(gx, gy, ignore_rect):
            # User is glancing at the HUD card — pause without resetting the last emitted anchor
            self.reset()
            return None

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
