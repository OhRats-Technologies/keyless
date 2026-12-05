"""Contract tests for the native macOS floating assistant HUD state machine."""

from __future__ import annotations

import json
from pathlib import Path

from keyless.platform.macos.assistant_hud import compute_hud_state


def test_hud_hidden_when_empty_or_stale(tmp_path: Path) -> None:
    st = compute_hud_state(tmp_path, now_s=1000.0, now_ns=1_000_000_000_000)
    assert st.visible is False
    assert st.phase == ""

    (tmp_path / "assistant.json").write_text(
        json.dumps({"phase": "idle", "timestamp_s": 999.9, "response": "ignored"})
    )
    st_idle = compute_hud_state(tmp_path, now_s=1000.0, now_ns=1_000_000_000_000)
    assert st_idle.visible is False


def test_hud_shows_thinking_and_responding_states(tmp_path: Path) -> None:
    (tmp_path / "level.json").write_text(json.dumps({"rms": 0.08, "timestamp_s": 999.9}))
    (tmp_path / "transcript.json").write_text(
        json.dumps({"text": "Click on Settings", "timestamp_ns": 999_000_000_000, "final": True})
    )
    (tmp_path / "assistant.json").write_text(
        json.dumps(
            {
                "phase": "thinking",
                "transcript": "Click on Settings",
                "reasoning": "Analyzing command...",
                "response": "",
                "timestamp_s": 999.5,
            }
        )
    )
    st = compute_hud_state(tmp_path, now_s=1000.0, now_ns=1_000_000_000_000)
    assert st.visible is True
    assert st.phase == "thinking"
    assert st.badge == "Thinking"
    assert st.transcript == "Click on Settings"
    assert st.response == "Click on Settings"

    (tmp_path / "assistant.json").write_text(
        json.dumps(
            {
                "phase": "acting",
                "transcript": "Click on Settings",
                "reasoning": "d1 System-1 - click_target - Settings - (120, 220)",
                "response": "Tier-0.5 Desktop AT-SPI ('Settings') -> (120, 220)",
                "timestamp_s": 999.8,
            }
        )
    )
    st2 = compute_hud_state(tmp_path, now_s=1000.0, now_ns=1_000_000_000_000)
    assert st2.visible is True
    assert st2.badge == "Action"
    assert "(120, 220)" in st2.reasoning
    assert "Settings" in st2.response
