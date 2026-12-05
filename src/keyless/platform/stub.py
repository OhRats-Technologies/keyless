"""Honest no-op backends for hosts where a capability does not exist.

Only the pieces the app still composes live here. Unsupported *platforms* are
reported by ``capabilities.unavailable_report``; there is no Windows package.
"""

from __future__ import annotations

from typing import Any

from keyless.platform.base import NotSupportedError


def _fail(os_name: str, feature: str) -> NotSupportedError:
    return NotSupportedError(f"{feature} is not implemented for {os_name} in this build.")


class UnsupportedPointer:
    """Pointer backend that refuses every action (used where input is unsupported)."""

    def __init__(self, os_name: str) -> None:
        self.os_name = os_name

    def move_absolute(self, x: float, y: float) -> None:
        raise _fail(self.os_name, "Pointer movement")

    def move_relative(self, dx: float, dy: float) -> None:
        raise _fail(self.os_name, "Pointer movement")

    def click(self, button: int = 1) -> None:
        raise _fail(self.os_name, "Pointer click")

    def double_click(self, button: int = 1) -> None:
        raise _fail(self.os_name, "Pointer click")

    def scroll(self, dy: int = 0, dx: int = 0) -> None:
        raise _fail(self.os_name, "Pointer scroll")

    def key_combo(self, *keys: str) -> None:
        raise _fail(self.os_name, "Keyboard injection")

    def type_text(self, text: str) -> None:
        raise _fail(self.os_name, "Text injection")

    def close(self) -> None:
        return None


class UnsupportedAccessibilityBridge:
    """Accessibility bridge for hosts with no AT-SPI/AX bridge wired."""

    def __init__(self, os_name: str) -> None:
        self.os_name = os_name

    @property
    def available(self) -> bool:
        return False

    def scan_active_window(self, max_nodes: int = 160) -> list[Any]:
        raise _fail(self.os_name, "Accessibility")

    def invoke(self, node_id: str, action: str = "click") -> bool:
        raise _fail(self.os_name, "Accessibility")

    def close(self) -> None:
        return None


__all__ = ["UnsupportedAccessibilityBridge", "UnsupportedPointer"]
