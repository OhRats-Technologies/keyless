"""Unit tests for zero-flash XDG ScreenCast + PipeWire desktop capture integration."""

from __future__ import annotations

import numpy as np

from keyless.platform.linux.screen import WaylandScreenCapturer


class _FakeScreenCast:
    def __init__(self, frame: np.ndarray) -> None:
        self._frame = frame
        self.alive = True
        self.closed = False

    def grab(self, *, timeout: float = 1.5) -> np.ndarray | None:
        return self._frame.copy()

    def close(self) -> None:
        self.closed = True
        self.alive = False


def test_wayland_capturer_prefers_screencast_over_screenshot_portal(monkeypatch) -> None:
    frame = np.full((1080, 1920, 3), 42, dtype=np.uint8)
    fake = _FakeScreenCast(frame)

    monkeypatch.setattr(
        "keyless.platform.linux.screencast.screencast_available",
        lambda: True,
    )
    monkeypatch.setattr(
        "keyless.platform.linux.screencast.PipeWireScreenCast",
        lambda: fake,
    )

    cap = WaylandScreenCapturer()
    # Make sure portal Screenshot is never touched if ScreenCast succeeds.
    monkeypatch.setattr(
        cap,
        "capture_full_desktop_portal",
        lambda: (_ for _ in ()).throw(AssertionError("Screenshot portal should not be called")),
    )

    crop, full = cap.capture_rect_with_full(100, 100, 200, 150, desktop_w=1920, desktop_h=1080)
    assert full is not None
    assert full.shape == (1080, 1920, 3)
    assert crop.shape == (150, 200, 3)
    cap.close()
    assert fake.closed is True
