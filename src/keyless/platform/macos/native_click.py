"""Trusted OS click at screen coordinates (Quartz CGEvent)."""

from __future__ import annotations

import time


def click_at(x: int, y: int) -> None:
    """Move and click the hardware pointer (a trusted gesture for the page)."""
    import Quartz  # type: ignore[import-not-found]

    point = (float(x), float(y))
    for event_type in (Quartz.kCGEventMouseMoved, Quartz.kCGEventLeftMouseDown,
                       Quartz.kCGEventLeftMouseUp):
        event = Quartz.CGEventCreateMouseEvent(None, event_type, point, 0)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)
        time.sleep(0.01)
