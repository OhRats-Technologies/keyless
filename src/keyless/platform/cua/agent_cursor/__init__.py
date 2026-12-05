"""cua-driver eye cursor: an independent agent overlay, never the OS pointer."""

from __future__ import annotations

from keyless.platform.cua.agent_cursor.geometry import contains, lerp
from keyless.platform.cua.agent_cursor.overlay import (
    CURSOR_MOTION,
    MOVE_INTERVAL_S,
    SESSION_LABEL,
    AgentCursorOverlay,
    OverlayState,
)
from keyless.platform.cua.agent_cursor.sink import AgentCursorSink, create_gaze_sink

__all__ = [
    "AgentCursorOverlay",
    "AgentCursorSink",
    "CURSOR_MOTION",
    "MOVE_INTERVAL_S",
    "OverlayState",
    "SESSION_LABEL",
    "contains",
    "create_gaze_sink",
    "lerp",
]
