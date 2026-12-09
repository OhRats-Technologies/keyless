"""macOS push-to-talk key polling: code mapping and edge detection."""

from __future__ import annotations

from keyless.config import AppConfig
from keyless.platform.macos.hotkeys import (
    KeyStateTracker,
    resolve_keycode,
    resolve_ptt_keycode,
)


def test_hands_free_always_on_voice_is_default():
    assert AppConfig().always_on_voice is True


def test_space_is_replaced_by_right_control_for_ptt():
    assert resolve_keycode("KEY_SPACE") == 49
    assert resolve_ptt_keycode("KEY_SPACE") == ("KEY_RIGHTALT", 61)
    assert resolve_ptt_keycode("KEY_RIGHTCTRL") == ("KEY_RIGHTCTRL", 62)
    assert resolve_ptt_keycode("KEY_RIGHTALT") == ("KEY_RIGHTALT", 61)
    assert resolve_ptt_keycode("KEY_F6") == ("KEY_F6", 97)
    assert resolve_ptt_keycode("KEY_UNKNOWN")[1] is None


def test_key_state_tracker_emits_edges_only():
    calls: list[str] = []
    tracker = KeyStateTracker(lambda: calls.append("down"), lambda: calls.append("up"))
    for sample in (False, True, True, False, False, True, False):
        tracker.update(sample)
    assert calls == ["down", "up", "down", "up"]
