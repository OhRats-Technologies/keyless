"""Unit tests for Silent Blink Mode (blink gesture classifier, dwell tracker, and LLM assistant)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from keyless.routing.silent_assistant import (
    ScreenStateSnapshot,
    SilentBlinkAssistant,
    collect_screen_state,
)
from keyless.vision.blink_gestures import (
    BlinkEvent,
    BlinkGesture,
    BlinkGestureConfig,
    BlinkGestureDetector,
    GazeDwellTracker,
)


def _feed_blink(
    det: BlinkGestureDetector,
    start_t: float,
    dur_s: float,
    *,
    left: float = 0.9,
    right: float = 0.9,
    gaze_xy: tuple[float, float] = (500.0, 400.0),
) -> BlinkEvent | None:
    """Simulate eyes open -> closed for dur_s -> open."""
    ev = det.update(0.05, 0.05, start_t - 0.02, gaze_xy=gaze_xy)
    assert ev is None
    ev = det.update(left, right, start_t, gaze_xy=gaze_xy)
    assert ev is None
    ev = det.update(left, right, start_t + dur_s * 0.5, gaze_xy=gaze_xy)
    assert ev is None
    return det.update(0.05, 0.05, start_t + dur_s, gaze_xy=gaze_xy)


def test_spontaneous_blink_is_ignored() -> None:
    det = BlinkGestureDetector(BlinkGestureConfig())
    ev = _feed_blink(det, 1.0, 0.16)
    assert ev is None
    # Even after the double-blink gap passes, a short single blink never fires YES
    assert det.update(0.05, 0.05, 2.0) is None


def test_deliberate_single_blink_emits_yes_after_disambiguation_window() -> None:
    det = BlinkGestureDetector(BlinkGestureConfig())
    ev = _feed_blink(det, 1.0, 0.45, gaze_xy=(640.0, 320.0))
    assert ev is None  # Waiting to make sure a second blink doesn't turn it into RECONSIDER
    assert det.update(0.05, 0.05, 1.70, gaze_xy=(640.0, 320.0)) is None
    confirmed = det.update(0.05, 0.05, 2.05, gaze_xy=(640.0, 320.0))
    assert confirmed is not None
    assert confirmed.gesture is BlinkGesture.YES
    assert confirmed.blink_count == 1
    assert confirmed.gaze_xy == (640.0, 320.0)


def test_double_blink_emits_reconsider() -> None:
    det = BlinkGestureDetector(BlinkGestureConfig())
    ev1 = _feed_blink(det, 1.0, 0.18, gaze_xy=(300.0, 200.0))
    assert ev1 is None
    ev2 = _feed_blink(det, 1.38, 0.18, gaze_xy=(305.0, 202.0))
    assert ev2 is not None
    assert ev2.gesture is BlinkGesture.RECONSIDER
    assert ev2.blink_count == 2
    assert ev2.gaze_xy == (300.0, 200.0)


def test_extended_blink_emits_navigate_and_prolonged_closure_is_ignored() -> None:
    det = BlinkGestureDetector(BlinkGestureConfig())
    nav = _feed_blink(det, 1.0, 1.05, gaze_xy=(800.0, 500.0))
    assert nav is not None
    assert nav.gesture is BlinkGesture.NAVIGATE

    # Wait out cooldown, then close eyes for 3.0s (resting eyes) -> ignored
    resting = _feed_blink(det, 4.0, 3.0, gaze_xy=(800.0, 500.0))
    assert resting is None
    assert det.update(0.05, 0.05, 8.0) is None


def test_bilateral_requirement_ignores_single_eye_wink() -> None:
    det = BlinkGestureDetector(BlinkGestureConfig(require_both_eyes=True))
    ev = _feed_blink(det, 1.0, 0.45, left=0.95, right=0.05)
    assert ev is None
    assert det.update(0.05, 0.05, 2.2) is None


def test_gaze_dwell_tracker_triggers_only_on_new_settled_region() -> None:
    tracker = GazeDwellTracker(dwell_ms=1000.0, radius_px=80.0, shift_px=150.0, cooldown_ms=1000.0)
    assert tracker.update((200.0, 200.0), 0.0) is None
    assert tracker.update((210.0, 205.0), 0.6) is None
    emitted = tracker.update((205.0, 200.0), 1.1)
    assert emitted == (205.0, 200.0)
    # Staying in the same spot should not spam
    assert tracker.update((210.0, 205.0), 3.0) is None
    # Moving to a new region and settling triggers again
    assert tracker.update((700.0, 500.0), 3.1) is None
    emitted2 = tracker.update((705.0, 495.0), 4.2)
    assert emitted2 == (705.0, 495.0)


@dataclass
class _FakeDispatchResult:
    route: str
    detail: str


class _FakeRouter:
    def __init__(self) -> None:
        self.commands: list[str] = []

    def dispatch(self, cmd: str) -> _FakeDispatchResult:
        self.commands.append(cmd)
        return _FakeDispatchResult(route="test", detail=f"Executed {cmd}")


class _FakeLLM:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self._responses = list(responses)
        self.prompts: list[tuple[str, str]] = []

    def complete(self, system: str, user: str, json_mode: bool = False) -> str:
        assert json_mode is True
        self.prompts.append((system, user))
        payload = self._responses.pop(0)
        return json.dumps(payload)


def test_silent_assistant_propose_reconsider_navigate_and_yes_loop() -> None:
    now = [10.0]
    router = _FakeRouter()
    displays: list[tuple[str, str]] = []
    llm = _FakeLLM(
        [
            {"summary": "Click 'Send' button", "command": "click Send", "rationale": "Near gaze"},
            {"summary": "Click 'Attach file'", "command": "click Attach file", "rationale": "Next option"},
            {"summary": "Switch to Docs tab", "command": "go to tab Docs", "rationale": "Navigation"},
        ]
    )
    snap = ScreenStateSnapshot(
        active_app="firefox",
        window_title="Inbox - Mail",
        gaze_xy=(420.0, 310.0),
        browser_url="https://mail.example.com",
        browser_title="Inbox",
        open_tabs=("Inbox", "Docs"),
        ui_elements=(
            {"source": "browser", "label": "Send", "role": "button", "x": 425, "y": 315, "dist_px": 7},
            {"source": "browser", "label": "Attach file", "role": "button", "x": 490, "y": 315, "dist_px": 70},
        ),
    )

    assistant = SilentBlinkAssistant(
        router=router,
        state_reader=lambda: snap,
        llm_agent=llm,
        on_display=lambda text, src: displays.append((text, src)),
        clock=lambda: now[0],
    )

    # First YES with no active proposal safely prepares a proposal without firing blindly
    out1 = assistant.handle_blink(BlinkEvent(BlinkGesture.YES, now[0], 0.45, 1, snap.gaze_xy))
    assert out1.kind == "proposed"
    assert router.commands == []
    assert assistant.current_proposal is not None
    assert assistant.current_proposal.command == "click Send"
    assert displays[-1][1] == "silent_blink"

    # Double blink -> RECONSIDER rejects "click Send" and asks LLM for next alternative
    now[0] += 1.0
    out2 = assistant.handle_blink(BlinkEvent(BlinkGesture.RECONSIDER, now[0], 0.18, 2, snap.gaze_xy))
    assert out2.kind == "reconsidered"
    assert "click Send" in assistant.rejected_commands
    assert "click Send" in llm.prompts[-1][1]
    assert assistant.current_proposal is not None
    assert assistant.current_proposal.command == "click Attach file"

    # Extended blink -> NAVIGATE asks for a navigation action
    now[0] += 1.0
    out3 = assistant.handle_blink(BlinkEvent(BlinkGesture.NAVIGATE, now[0], 1.1, 1, snap.gaze_xy))
    assert out3.kind == "navigate"
    assert assistant.current_proposal is not None
    assert assistant.current_proposal.command == "go to tab Docs"

    # Deliberate blink -> YES confirms and executes the active proposal via VoiceCommandRouter
    now[0] += 1.0
    out4 = assistant.handle_blink(BlinkEvent(BlinkGesture.YES, now[0], 0.45, 1, snap.gaze_xy))
    assert out4.kind == "executed"
    assert router.commands == ["go to tab Docs"]
    assert assistant.current_proposal is None
    assert assistant.rejected_commands == []
    assert len(assistant.recent_actions) == 1


def test_silent_assistant_deterministic_fallback_without_llm() -> None:
    router = _FakeRouter()
    snap = ScreenStateSnapshot(
        active_app="firefox",
        window_title="Article",
        gaze_xy=(200.0, 200.0),
        browser_title="Article",
        open_tabs=("Article", "Calendar"),
        ui_elements=(
            {"source": "browser", "label": "Next page", "role": "link", "x": 210, "y": 205, "dist_px": 11},
            {"source": "browser", "label": "Share", "role": "button", "x": 320, "y": 210, "dist_px": 120},
        ),
    )
    assistant = SilentBlinkAssistant(router=router, state_reader=lambda: snap, llm_agent=None)

    prop = assistant.propose(mode="act")
    assert prop.command == "click Next page"

    recons = assistant.handle_blink(BlinkEvent(BlinkGesture.RECONSIDER, 2.0, 0.2, 2, snap.gaze_xy))
    assert recons.proposal is not None and recons.proposal.command == "click Share"

    nav = assistant.handle_blink(BlinkEvent(BlinkGesture.NAVIGATE, 3.0, 1.0, 1, snap.gaze_xy))
    assert nav.proposal is not None and nav.proposal.command == "go to tab Calendar"

    yes = assistant.handle_blink(BlinkEvent(BlinkGesture.YES, 4.0, 0.45, 1, snap.gaze_xy))
    assert yes.kind == "executed"
    assert router.commands == ["go to tab Calendar"]


def test_collect_screen_state_merges_and_ranks_nearest_elements() -> None:
    @dataclass
    class _Node:
        name: str
        role: str
        center_x: int
        center_y: int

    class _FakeAtspi:
        def get_active_window_info(self) -> tuple[str, str]:
            return ("code", "main.py - VS Code")

        def scan_active_window(self, max_nodes: int = 80) -> list[_Node]:
            return [
                _Node("Explorer", "push-button", 40, 200),
                _Node("Run", "push-button", 500, 100),
            ]

    snap = collect_screen_state(gaze_xy=(490.0, 110.0), desktop_atspi=_FakeAtspi())
    assert snap.active_app == "code"
    assert snap.window_title == "main.py - VS Code"
    assert len(snap.ui_elements) == 2
    assert snap.ui_elements[0]["label"] == "Run"
