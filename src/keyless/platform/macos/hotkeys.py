"""macOS push-to-talk: a listen-only ``CGEventTap`` on the configured key.

``CGEventSourceKeyState`` (polling) does not report modifier keys at all — it
returns False for Option and Control — so a modifier PTT key can only be read
from events. The tap is listen-only and never blocks or injects anything.
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

NEEDS_PERMISSION = "input_monitoring"

# macOS virtual keycodes (Carbon kVK_*).
_KEYCODES: dict[str, int] = {
    "KEY_RIGHTCTRL": 62,
    "KEY_LEFTCTRL": 59,
    "KEY_RIGHTALT": 61,
    "KEY_LEFTALT": 58,
    "KEY_RIGHTSHIFT": 60,
    "KEY_LEFTSHIFT": 56,
    "KEY_RIGHTCMD": 54,
    "KEY_LEFTCMD": 55,
    "KEY_SPACE": 49,
    "KEY_F6": 97,
    "KEY_F8": 100,
    "KEY_F9": 101,
}

# Keys that type text: holding one to talk would record every word you type.
_TYPING_KEYS = frozenset({"KEY_SPACE"})


def resolve_keycode(name: str) -> int | None:
    return _KEYCODES.get((name or "").strip().upper())


def resolve_ptt_keycode(name: str) -> tuple[str, int | None]:
    """The key to listen for. A typing key is replaced by Right Option, not used."""
    raw = (name or "").strip().upper()
    if raw in _TYPING_KEYS:
        return "KEY_RIGHTALT", _KEYCODES["KEY_RIGHTALT"]
    return raw, _KEYCODES.get(raw)


class KeyStateTracker:
    """Turn a stream of is-down samples into press and release edges."""

    def __init__(self, on_press: Callable[[], None], on_release: Callable[[], None]) -> None:
        self._on_press = on_press
        self._on_release = on_release
        self._down = False

    def update(self, is_down: bool) -> None:
        if is_down and not self._down:
            self._down = True
            self._on_press()
        elif not is_down and self._down:
            self._down = False
            self._on_release()


def _quartz() -> Any | None:
    try:
        import Quartz  # type: ignore[import-not-found]
    except ImportError:
        logger.info("pyobjc Quartz is not installed; macOS push-to-talk is off")
        return None
    return Quartz


def _modifier_flag(quartz: Any, keycode: int) -> int | None:
    if keycode in (58, 61):
        return quartz.kCGEventFlagMaskAlternate
    if keycode in (59, 62):
        return quartz.kCGEventFlagMaskControl
    if keycode in (56, 60):
        return quartz.kCGEventFlagMaskShift
    if keycode in (54, 55):
        return quartz.kCGEventFlagMaskCommand
    if keycode == 63:
        return quartz.kCGEventFlagMaskSecondaryFn
    return None


class QuartzHotkeyMonitor:
    """Listen for one key; press on the down edge, release on the up edge."""

    def __init__(
        self,
        keycode: int,
        on_press: Callable[[], None],
        on_release: Callable[[], None],
    ) -> None:
        self._keycode = keycode
        self._tracker = KeyStateTracker(on_press, on_release)
        self._ready = threading.Event()
        self._ok = False
        self._tap: Any | None = None
        self._loop: Any | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> bool:
        """Start the tap; False when the OS refuses it (permission or Quartz)."""
        if _quartz() is None:
            return False
        self._thread = threading.Thread(target=self._run, name="macos-ptt", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=1.0)
        return self._ok

    def _callback(self, proxy: Any, etype: int, event: Any, refcon: Any) -> Any:
        quartz = _quartz()
        if quartz is None:
            return event
        try:
            if etype in (quartz.kCGEventTapDisabledByTimeout, quartz.kCGEventTapDisabledByUserInput):
                if self._tap is not None:
                    quartz.CGEventTapEnable(self._tap, True)
                return event
            if quartz.CGEventGetIntegerValueField(event, quartz.kCGKeyboardEventKeycode) != self._keycode:
                return event
            if etype == quartz.kCGEventFlagsChanged:
                flag = _modifier_flag(quartz, self._keycode)
                self._tracker.update(bool(flag and quartz.CGEventGetFlags(event) & flag))
            elif etype == quartz.kCGEventKeyDown:
                self._tracker.update(True)
            elif etype == quartz.kCGEventKeyUp:
                self._tracker.update(False)
        except Exception:
            logger.debug("PTT tap handler failed", exc_info=True)
        return event

    def _run(self) -> None:
        quartz = _quartz()
        if quartz is None:
            self._ready.set()
            return
        try:
            mask = (
                quartz.CGEventMaskBit(quartz.kCGEventFlagsChanged)
                | quartz.CGEventMaskBit(quartz.kCGEventKeyDown)
                | quartz.CGEventMaskBit(quartz.kCGEventKeyUp)
            )
            tap = quartz.CGEventTapCreate(
                quartz.kCGSessionEventTap,
                quartz.kCGHeadInsertEventTap,
                quartz.kCGEventTapOptionListenOnly,
                mask,
                self._callback,
                None,
            )
            if tap is None:
                logger.info("PTT event tap unavailable (%s)", NEEDS_PERMISSION)
                return
            source = quartz.CFMachPortCreateRunLoopSource(None, tap, 0)
            loop = quartz.CFRunLoopGetCurrent()
            quartz.CFRunLoopAddSource(loop, source, quartz.kCFRunLoopCommonModes)
            quartz.CGEventTapEnable(tap, True)
            self._tap, self._loop, self._ok = tap, loop, True
        except Exception as exc:
            logger.info("PTT event tap failed: %s", exc)
            return
        finally:
            self._ready.set()
        quartz.CFRunLoopRun()
        quartz.CGEventTapEnable(tap, False)

    def stop(self) -> None:
        if self._loop is not None:
            quartz = _quartz()
            if quartz is not None:
                quartz.CFRunLoopStop(self._loop)
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.0)
