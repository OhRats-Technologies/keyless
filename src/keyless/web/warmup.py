"""Retired pursuit warm-up: the routes answer with a fixed notice, never a session."""

from __future__ import annotations

from typing import Any

_REMOVED: dict[str, Any] = {"state": "legacy_removed", "has_profile": False, "profile": None}


class WarmupMixin:
    def calibration_profile(self) -> dict[str, Any]:
        return {"has_profile": False, "profile": None}

    def start_calibration(self, *, connector: str | None = None, use_overlay: bool = True) -> dict[str, Any]:
        return dict(_REMOVED)

    def calibration_status(self) -> dict[str, Any]:
        return dict(_REMOVED)

    def set_calibration_viewport(self, fullscreen: bool) -> dict[str, Any]:
        return dict(_REMOVED)

    def cancel_calibration(self) -> dict[str, Any]:
        return dict(_REMOVED)

    def forget_calibration(self) -> dict[str, Any]:
        return self.calibration_profile()
