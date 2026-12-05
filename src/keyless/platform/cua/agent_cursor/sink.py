"""Gaze movement sink: overlay for motion, action pointer for everything else.

Motion never reaches the real pointer. Clicks and scrolls target the window
under the eye cursor through cua-driver, and a miss leaves the hardware pointer
untouched rather than warping it.
"""

from __future__ import annotations

import logging
import sys

from keyless.platform.cua.agent_cursor.overlay import AgentCursorOverlay

logger = logging.getLogger(__name__)


class AgentCursorSink:
    """Gaze movement sink: overlay for motion, action pointer for everything else."""

    is_agent_cursor_sink = True

    def __init__(self, overlay: AgentCursorOverlay, action_pointer: object | None = None) -> None:
        self._overlay = overlay
        self._action = action_pointer
        self._pos: tuple[float, float] | None = None

    @property
    def overlay(self) -> AgentCursorOverlay:
        return self._overlay

    def move_absolute(self, x: float, y: float) -> None:
        self._pos = (float(x), float(y))
        self._overlay.move_absolute(x, y)
        note = getattr(self._action, "note_gaze_position", None)
        if callable(note):
            note(x, y)

    def move_relative(self, dx: float, dy: float) -> None:
        if self._pos is not None:
            self._pos = (self._pos[0] + float(dx), self._pos[1] + float(dy))
        self._overlay.move_relative(dx, dy)

    def acknowledge(self, x: float, y: float) -> None:
        self._overlay.acknowledge_at(x, y)

    def click(self, button: int = 1) -> None:
        self._click_at(button, count=1)

    def double_click(self, button: int = 1) -> None:
        self._click_at(button, count=2)

    def _click_at(self, button: int, *, count: int) -> None:
        if self._pos is None:
            logger.warning("Eye cursor has no position yet; click not sent.")
            return
        name = {1: "left", 2: "right", 3: "middle"}.get(button, "left")
        if not self._overlay.click_at(self._pos[0], self._pos[1], button=name, count=count):
            logger.warning(
                "Eye cursor found no clickable window at (%.0f, %.0f); "
                "the real pointer was left untouched.",
                self._pos[0],
                self._pos[1],
            )

    def scroll(self, dy: int = 0, dx: int = 0) -> None:
        if self._pos is None:
            return
        if dy:
            direction = "down" if dy < 0 else "up"
            self._overlay.scroll_at(self._pos[0], self._pos[1], direction=direction, amount=abs(int(dy)))
        if dx:
            direction = "right" if dx > 0 else "left"
            self._overlay.scroll_at(self._pos[0], self._pos[1], direction=direction, amount=abs(int(dx)))

    def __getattr__(self, name: str):  # noqa: ANN001 - transparent action-pointer delegate
        if self._action is None:
            raise AttributeError(name)
        return getattr(self._action, name)

    def close(self) -> None:
        self._overlay.close()
        closer = getattr(self._action, "close", None)
        if callable(closer):
            closer()


def create_gaze_sink(
    config: object,
    action_pointer: object,
    dry_run: bool,
) -> tuple[object, AgentCursorOverlay | None, bool]:
    """Build the eye-cursor sink, or explain why gaze stays internal.

    Returns ``(pointer, overlay, move_enabled)``. On macOS with the overlay
    enabled, the returned pointer draws motion on cua-driver's own cursor and
    delegates every other action to ``action_pointer``. If the overlay cannot
    start, ``move_enabled`` is False so the gaze loop never falls back to
    warping the real pointer.
    """
    if getattr(action_pointer, "is_agent_cursor_sink", False):
        return action_pointer, None, True

    control = bool(getattr(config, "gaze_cursor_control", False))
    overlay_requested = (
        control
        and not dry_run
        and bool(getattr(config, "gaze_cursor_overlay", True))
        and sys.platform == "darwin"
    )
    if not overlay_requested:
        return action_pointer, None, control

    available, reason = AgentCursorOverlay.available()
    if not available:
        logger.warning("Eye cursor stays internal: %s", reason)
        return action_pointer, None, False
    from keyless.config.paths import current_paths
    from keyless.platform.macos.gaze_cursor import claim_eye_cursor

    # Exactly one eye cursor (AGENTS rule 4): the gaze publisher usually owns it.
    ownership = claim_eye_cursor(current_paths().cache_dir)
    if ownership is None:
        logger.info("Eye cursor is drawn by the gaze publisher; the daemon stays internal.")
        return action_pointer, None, False
    overlay = AgentCursorOverlay()
    overlay.ownership = ownership  # held for the overlay's lifetime; the OS frees it on exit
    return AgentCursorSink(overlay, action_pointer), overlay, True


__all__ = ["AgentCursorSink", "create_gaze_sink"]
