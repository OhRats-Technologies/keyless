"""Keep exactly one cursor on screen: the hardware pointer while the mouse is
in use, the cua eye overlay while the mouse rests.

The cursor owner is one enum value, so "zero cursors" and "two cursors" are not
representable as states. A handoff applies the two OS effects in the only order
that keeps the wrong state off screen, and rolls back if the second effect
fails. ``CursorState.DEGRADED`` is the sole non-settled value: it is reached
only when an effect and its rollback both fail, and the next poll retries a
return to the hardware pointer.

This module is independent of any gaze model. It coordinates two already
rendered cursors: the system pointer (``CGDisplayHideCursor``/``ShowCursor``)
and the cua-driver agent cursor (``set_visible``).
"""

from __future__ import annotations

import ctypes
import logging
import math
import threading
import time
from collections.abc import Callable
from enum import Enum

logger = logging.getLogger(__name__)


class CursorState(Enum):
    """Which cursor owns the screen. Visibility is derived, never stored twice."""

    HARDWARE_VISIBLE = "hardware_visible"
    EYE_OVERLAY = "eye_overlay"
    # An OS effect and its rollback both failed: the on-screen result is
    # unknown until the next poll reconciles to the hardware pointer.
    DEGRADED = "degraded"

    @property
    def system_cursor_visible(self) -> bool:
        return self is CursorState.HARDWARE_VISIBLE

    @property
    def eye_visible(self) -> bool:
        return self is CursorState.EYE_OVERLAY

    @property
    def settled(self) -> bool:
        return self is not CursorState.DEGRADED


class CursorEvent(Enum):
    START = "start"
    STOP = "stop"
    POLL = "poll"
    USER_CLICK = "user_click"
    USER_MOVE = "user_move"
    ALLOW_EYE = "allow_eye"
    DISALLOW_EYE = "disallow_eye"


class CursorInvariantError(RuntimeError):
    """A transition tried to show the eye overlay while it is unavailable."""


def next_state(
    state: CursorState,
    event: CursorEvent,
    *,
    eye_ready: bool,
    idle_elapsed: bool,
) -> CursorState:
    """The handoff transition table as a pure function.

    ``eye_ready`` and ``idle_elapsed`` are inputs, not state: readiness comes
    from the overlay and the idle timer from the clock, so the same table is
    exhaustive and deterministic to test.
    """
    if state is CursorState.DEGRADED:
        # Recovery is always safe: hide the overlay, then show the pointer.
        return CursorState.HARDWARE_VISIBLE
    if event in (
        CursorEvent.STOP,
        CursorEvent.USER_CLICK,
        CursorEvent.USER_MOVE,
        CursorEvent.DISALLOW_EYE,
    ):
        return CursorState.HARDWARE_VISIBLE
    if event is CursorEvent.START:
        return CursorState.EYE_OVERLAY if eye_ready else CursorState.HARDWARE_VISIBLE
    if event is CursorEvent.POLL:
        if not eye_ready:
            return CursorState.HARDWARE_VISIBLE
        if state is CursorState.HARDWARE_VISIBLE and idle_elapsed:
            return CursorState.EYE_OVERLAY
        return state
    # ALLOW_EYE only grants availability; the idle poll performs the handoff.
    if state is CursorState.EYE_OVERLAY and not eye_ready:
        return CursorState.HARDWARE_VISIBLE
    return state


class MacOSPointerVisibility:
    """Threaded coordinator that drives the transition table against real effects."""

    def __init__(
        self,
        eye_cursor: object,
        *,
        idle_switch_sec: float = 1.2,
        move_threshold_px: float = 2.0,
        poll_hz: float = 120.0,
        clock: Callable[[], float] = time.monotonic,
        read_button: Callable[[], bool] | None = None,
        read_position: Callable[[], tuple[float, float]] | None = None,
        hide_cursor: Callable[[], None] | None = None,
        show_cursor: Callable[[], None] | None = None,
    ) -> None:
        self._eye = eye_cursor
        self._idle_switch = float(idle_switch_sec)
        self._threshold = float(move_threshold_px)
        self._period = 1.0 / max(20.0, float(poll_hz))
        self._clock = clock
        self._read_button = read_button or _left_button_down
        self._read_position = read_position or _cursor_point
        self._hide_cursor_fn = hide_cursor or _hide_cursor
        self._show_cursor_fn = show_cursor or _show_cursor
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_x: float | None = None
        self._last_y: float | None = None
        self._last_activity = self._clock()
        self._state = CursorState.HARDWARE_VISIBLE
        self._eye_allowed = True

    @property
    def state(self) -> CursorState:
        with self._lock:
            return self._state

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop.clear()
        with self._lock:
            # The overlay is created enabled and seeded on screen. Start from
            # the hardware pointer and reconcile explicitly, so a start while
            # the eye is disallowed hides the already-drawn overlay too.
            self._state = CursorState.HARDWARE_VISIBLE
            # Treat startup as already idle: the eye cursor takes over as soon
            # as the overlay reports ready, without waiting out a fresh timer.
            now = self._clock()
            self._last_activity = now - self._idle_switch
            try:
                self._last_x, self._last_y = self._read_position()
            except Exception as exc:  # pragma: no cover - OS read guard
                logger.debug("Pointer position unavailable at start: %s", exc)
                self._last_x = self._last_y = None
            if self._eye_ready():
                self._transition_locked(CursorEvent.START, now)
            else:
                self._set_overlay(False)
        self._thread = threading.Thread(
            target=self._loop, name="macos-pointer-mode", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        thread = self._thread
        self._thread = None
        if thread is not None and thread.is_alive():
            thread.join(timeout=1.0)
        with self._lock:
            self._transition_locked(CursorEvent.STOP, self._clock())

    def set_eye_allowed(self, allowed: bool) -> None:
        """Gate the eye cursor (face lost, overlay not ready).

        Disallowing performs the same synchronous handoff as a click, so exactly
        one cursor stays on screen. Allowing lets the normal idle rule bring the
        eye cursor back.
        """
        with self._lock:
            allowed = bool(allowed)
            if self._eye_allowed == allowed:
                return
            self._eye_allowed = allowed
            event = CursorEvent.ALLOW_EYE if allowed else CursorEvent.DISALLOW_EYE
            self._transition_locked(event, self._clock())

    def poll_once(self, now: float) -> None:
        x, y = self._read_position()
        pressed = bool(self._read_button())
        moved = self._is_move(x, y)
        self._last_x, self._last_y = float(x), float(y)
        with self._lock:
            if pressed or moved:
                self._last_activity = now
                event = CursorEvent.USER_CLICK if pressed else CursorEvent.USER_MOVE
            else:
                event = CursorEvent.POLL
            self._transition_locked(event, now)

    def _is_move(self, x: float, y: float) -> bool:
        if self._last_x is None or self._last_y is None:
            return False
        return math.hypot(x - self._last_x, y - self._last_y) > self._threshold

    def _eye_ready(self) -> bool:
        return self._eye_allowed and bool(getattr(self._eye, "ready", True))

    def _transition_locked(self, event: CursorEvent, now: float) -> None:
        eye_ready = self._eye_ready()
        idle_elapsed = (now - self._last_activity) >= self._idle_switch
        target = next_state(
            self._state, event, eye_ready=eye_ready, idle_elapsed=idle_elapsed
        )
        if target is CursorState.EYE_OVERLAY and not eye_ready:
            raise CursorInvariantError("eye overlay requested while unavailable")
        self._apply_locked(target)

    def _apply_locked(self, target: CursorState) -> None:
        if target is self._state:
            return
        if target is CursorState.DEGRADED:
            self._state = CursorState.DEGRADED
            return
        if target is CursorState.EYE_OVERLAY:
            outcome = self._enter_eye()
        else:
            outcome = self._enter_hardware()
        if outcome is True:
            self._state = target
        elif outcome is None:
            self._state = CursorState.DEGRADED
        # outcome False: the failed effect was rolled back, so the previous
        # state still describes the screen; leave it to the next poll.

    def _enter_eye(self) -> bool | None:
        # Overlay first, then hide the pointer: a failure can only leave the
        # pointer visible, never two cursors.
        if not self._set_overlay(True):
            return False
        try:
            self._hide_cursor_fn()
        except Exception as exc:  # pragma: no cover - display guard
            logger.warning("Could not hide the system cursor: %s", exc)
            return False if self._set_overlay(False) else None
        return True

    def _enter_hardware(self) -> bool | None:
        # Overlay off first, then show the pointer: a failure can only leave
        # the overlay visible, never two cursors.
        if not self._set_overlay(False):
            return None
        try:
            self._show_cursor_fn()
        except Exception as exc:  # pragma: no cover - display guard
            logger.warning("Could not show the system cursor: %s", exc)
            return False if self._set_overlay(True) else None
        return True

    def _set_overlay(self, visible: bool) -> bool:
        try:
            self._eye.set_visible(visible)  # type: ignore[attr-defined]
            return True
        except Exception as exc:  # pragma: no cover - overlay guard
            logger.warning("Could not update the eye cursor: %s", exc)
            return False

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.poll_once(self._clock())
            except Exception as exc:  # pragma: no cover - OS polling guard
                logger.debug("Pointer mode poll failed: %s", exc)
                time.sleep(0.1)
                continue
            time.sleep(self._period)


def _display_id() -> int:
    _load_coregraphics()
    from keyless.platform.macos.pointer import _fn

    main = _fn("CGMainDisplayID", ctypes.c_uint32, [])
    return int(main())


def _hide_cursor() -> None:
    from keyless.platform.macos.pointer import _fn

    hide = _fn("CGDisplayHideCursor", ctypes.c_int32, [ctypes.c_uint32])
    hide(_display_id())


def _show_cursor() -> None:
    from keyless.platform.macos.pointer import _fn

    show = _fn("CGDisplayShowCursor", ctypes.c_int32, [ctypes.c_uint32])
    show(_display_id())


def _load_coregraphics() -> bool:
    from keyless.platform.macos.pointer import _load

    if not _load():
        raise RuntimeError("CoreGraphics unavailable; cannot control the pointer.")
    return True


def _left_button_down() -> bool:
    # NSEvent's global state is the most direct read and does not need an
    # event tap; fall back to the Quartz session state if AppKit is unavailable.
    try:
        from AppKit import NSEvent

        if int(NSEvent.pressedMouseButtons()) & 1:
            return True
    except Exception:
        pass

    _load_coregraphics()
    from keyless.platform.macos.pointer import _fn

    state = _fn("CGEventSourceButtonState", ctypes.c_bool, [ctypes.c_int, ctypes.c_uint])
    return bool(state(0, 0))


def _cursor_point() -> tuple[float, float]:
    _load_coregraphics()
    from keyless.platform.macos.pointer import _CGPoint, _fn

    create = _fn("CGEventCreate", ctypes.c_void_p, [ctypes.c_void_p])
    get_loc = _fn("CGEventGetLocation", _CGPoint, [ctypes.c_void_p])
    release = _fn("CFRelease", None, [ctypes.c_void_p])
    event = create(None)
    if not event:
        raise RuntimeError("Could not read the global pointer position.")
    try:
        point = get_loc(event)
        return float(point.x), float(point.y)
    finally:
        release(event)


__all__ = [
    "CursorEvent",
    "CursorInvariantError",
    "CursorState",
    "MacOSPointerVisibility",
    "next_state",
]
