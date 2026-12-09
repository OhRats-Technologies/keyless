"""Unit tests for Silent Mode (long blink, head-angle L/R/U/D, gaze dwell, and LLM assistant)."""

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
    HeadGestureConfig,
    HeadGestureDetector,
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


def _feed_head_flick(
    det: HeadGestureDetector,
    start_t: float,
    yaw_peak: float,
    pitch_peak: float,
    hold_s: float = 0.22,
    *,
    base_yaw: float = 0.0,
    base_pitch: float = 0.0,
    neutral_gaze: tuple[float, float] = (500.0, 400.0),
    flick_gaze: tuple[float, float] = (120.0, 400.0),
) -> BlinkEvent | None:
    """Simulate neutral posture -> head angle flick -> return to neutral."""
    assert det.update(base_yaw, base_pitch, start_t - 0.10, gaze_xy=neutral_gaze) is None
    assert det.update(base_yaw, base_pitch, start_t - 0.05, gaze_xy=neutral_gaze) is None
    assert det.update(yaw_peak, pitch_peak, start_t, gaze_xy=flick_gaze) is None
    assert det.update(yaw_peak, pitch_peak, start_t + hold_s * 0.5, gaze_xy=flick_gaze) is None
    return det.update(base_yaw, base_pitch, start_t + hold_s, gaze_xy=neutral_gaze)


def test_tired_rapid_blinking_produces_zero_false_triggers() -> None:
    """Default config disables double-blink so tired/frequent natural blinking never fires."""
    det = BlinkGestureDetector(BlinkGestureConfig())
    for i in range(5):
        t = 1.0 + i * 0.30
        assert _feed_blink(det, t, 0.16) is None
    assert det.update(0.05, 0.05, 4.0) is None


def test_long_blink_emits_yes_immediately_on_release() -> None:
    det = BlinkGestureDetector(BlinkGestureConfig())
    ev = _feed_blink(det, 1.0, 0.35, gaze_xy=(640.0, 320.0))
    assert ev is not None
    assert ev.gesture is BlinkGesture.YES
    assert ev.source == "blink"
    assert ev.blink_count == 1
    assert ev.gaze_xy == (640.0, 320.0)


def test_off_axis_asymmetric_bilateral_blink_still_triggers_yes() -> None:
    """Camera asymmetry (e.g., 0.62 / 0.34) triggers YES while single-eye wink is still ignored."""
    det = BlinkGestureDetector(BlinkGestureConfig(require_both_eyes=True))
    ev = _feed_blink(det, 1.0, 0.35, left=0.62, right=0.34, gaze_xy=(500.0, 400.0))
    assert ev is not None and ev.gesture is BlinkGesture.YES


def test_prolonged_eye_closure_is_ignored() -> None:
    det = BlinkGestureDetector(BlinkGestureConfig())
    resting = _feed_blink(det, 1.0, 2.0, gaze_xy=(800.0, 500.0))
    assert resting is None
    assert det.update(0.05, 0.05, 4.0) is None


def test_bilateral_requirement_ignores_single_eye_wink() -> None:
    det = BlinkGestureDetector(BlinkGestureConfig(require_both_eyes=True))
    ev = _feed_blink(det, 1.0, 0.45, left=0.95, right=0.05)
    assert ev is None


def test_optional_legacy_double_blink_still_works_when_explicitly_enabled() -> None:
    det = BlinkGestureDetector(BlinkGestureConfig(enable_double_blink=True))
    assert _feed_blink(det, 1.0, 0.18, gaze_xy=(300.0, 200.0)) is None
    ev2 = _feed_blink(det, 1.38, 0.18, gaze_xy=(305.0, 202.0))
    assert ev2 is not None
    assert ev2.gesture is BlinkGesture.RECONSIDER
    assert ev2.blink_count == 2


def test_60hz_smooth_head_turn_is_not_swallowed_by_baseline() -> None:
    """Regression test: a realistic 60Hz smooth ramp turn of 9 deg over 0.35s must trigger."""
    det = HeadGestureDetector(HeadGestureConfig())
    t = 0.0
    dt = 1.0 / 60.0
    # 1 second of steady neutral posture at 60Hz
    for _ in range(60):
        assert det.update(1.0, -0.5, t, gaze_xy=(500.0, 400.0)) is None
        t += dt
    # Smoothly turn head 9 deg left over 20 frames (~333ms), hold 6 frames, return over 18 frames
    fired: list[BlinkEvent] = []
    for i in range(1, 21):
        yaw = 1.0 + 9.0 * (i / 20.0)
        ev = det.update(yaw, -0.5, t, gaze_xy=(200.0, 400.0))
        if ev is not None:
            fired.append(ev)
        t += dt
    for _ in range(6):
        ev = det.update(10.0, -0.5, t, gaze_xy=(200.0, 400.0))
        if ev is not None:
            fired.append(ev)
        t += dt
    for i in range(1, 19):
        yaw = 10.0 - 9.0 * (i / 18.0)
        ev = det.update(yaw, -0.5, t, gaze_xy=(500.0, 400.0))
        if ev is not None:
            fired.append(ev)
        t += dt

    assert len(fired) == 1
    assert fired[0].gesture is BlinkGesture.RECONSIDER
    assert fired[0].direction == "left"
    assert fired[0].gaze_xy == (500.0, 400.0)


def test_head_left_right_up_down_map_to_reconsider_navigate_and_scroll() -> None:
    det = HeadGestureDetector(HeadGestureConfig())
    assert det.update(2.0, -1.0, 0.0, gaze_xy=(600.0, 350.0)) is None

    ev_left = _feed_head_flick(
        det,
        1.0,
        yaw_peak=12.0,
        pitch_peak=-1.0,
        base_yaw=2.0,
        base_pitch=-1.0,
        neutral_gaze=(600.0, 350.0),
        flick_gaze=(100.0, 350.0),
    )
    assert ev_left is not None
    assert ev_left.gesture is BlinkGesture.RECONSIDER
    assert ev_left.source == "head"
    assert ev_left.direction == "left"
    assert ev_left.gaze_xy == (600.0, 350.0)

    ev_right = _feed_head_flick(
        det, 2.5, yaw_peak=-8.5, pitch_peak=-1.0, base_yaw=2.0, base_pitch=-1.0
    )
    assert ev_right is not None
    assert ev_right.gesture is BlinkGesture.NAVIGATE
    assert ev_right.direction == "right"

    ev_up = _feed_head_flick(
        det, 4.0, yaw_peak=2.0, pitch_peak=7.0, base_yaw=2.0, base_pitch=-1.0
    )
    assert ev_up is not None
    assert ev_up.gesture is BlinkGesture.SCROLL_UP
    assert ev_up.direction == "up"

    ev_down = _feed_head_flick(
        det, 5.5, yaw_peak=2.0, pitch_peak=-9.0, base_yaw=2.0, base_pitch=-1.0
    )
    assert ev_down is not None
    assert ev_down.gesture is BlinkGesture.SCROLL_DOWN
    assert ev_down.direction == "down"


def test_head_rebound_overshoot_does_not_fire_opposite_direction() -> None:
    det = HeadGestureDetector(HeadGestureConfig(cooldown_ms=480.0))
    assert det.update(0.0, 0.0, 0.0) is None
    ev = _feed_head_flick(det, 1.0, yaw_peak=11.0, pitch_peak=0.0, hold_s=0.20)
    assert ev is not None and ev.gesture is BlinkGesture.RECONSIDER
    assert det.update(-11.0, 0.0, 1.30) is None
    assert det.update(-11.0, 0.0, 1.42) is None
    assert det.update(0.0, 0.0, 1.50) is None


def test_sustained_head_turn_adapts_baseline_without_firing() -> None:
    """Looking over at a second monitor (> max_hold_ms) must not fire a gesture."""
    det = HeadGestureDetector(HeadGestureConfig(max_hold_ms=1100.0))
    assert det.update(0.0, 0.0, 0.0) is None
    for i in range(25):
        assert det.update(18.0, 0.0, 1.0 + i * 0.1) is None
    base = det.baseline_deg
    assert base is not None and base[0] > 8.0


def test_head_invert_flags_flip_directions() -> None:
    det = HeadGestureDetector(HeadGestureConfig(invert_yaw=True, invert_pitch=True))
    assert det.update(0.0, 0.0, 0.0) is None
    ev_r = _feed_head_flick(det, 1.0, yaw_peak=11.0, pitch_peak=0.0)
    assert ev_r is not None and ev_r.gesture is BlinkGesture.NAVIGATE
    ev_d = _feed_head_flick(det, 2.5, yaw_peak=0.0, pitch_peak=9.0)
    assert ev_d is not None and ev_d.gesture is BlinkGesture.SCROLL_DOWN


def test_head_detector_ignores_blink_jitter() -> None:
    det = HeadGestureDetector(HeadGestureConfig())
    assert det.update(0.0, 0.0, 0.0) is None
    assert det.update(16.0, 0.0, 1.0, is_blinking=True) is None
    assert det.update(16.0, 0.0, 1.2, is_blinking=True) is None
    assert det.update(0.0, 0.0, 1.3, is_blinking=False) is None


def test_gaze_dwell_tracker_triggers_only_on_new_settled_region() -> None:
    tracker = GazeDwellTracker(dwell_ms=900.0, radius_px=130.0, shift_px=110.0, cooldown_ms=1000.0)
    assert tracker.update((200.0, 200.0), 0.0) is None
    assert tracker.update((210.0, 205.0), 0.5) is None
    emitted = tracker.update((205.0, 200.0), 1.0)
    assert emitted == (205.0, 200.0)
    assert tracker.update((210.0, 205.0), 3.0) is None
    assert tracker.update((700.0, 500.0), 3.1) is None
    emitted2 = tracker.update((705.0, 495.0), 4.1)
    assert emitted2 == (705.0, 495.0)


@dataclass
class _FakeDispatchResult:
    route: str
    detail: str


class _FakePointer:
    def __init__(self) -> None:
        self.moves: list[tuple[int, int]] = []
        self.clicks: list[int] = []

    def move_absolute(self, x: float, y: float) -> None:
        self.moves.append((int(x), int(y)))

    def click(self, btn: int) -> None:
        self.clicks.append(int(btn))

    def double_click(self, btn: int) -> None:
        self.clicks.append(int(btn))


class _FakeRouter:
    def __init__(self, *, miss_clicks: bool = False) -> None:
        self.commands: list[str] = []
        self.miss_clicks = miss_clicks
        self.pointer = _FakePointer()

    def dispatch(self, cmd: str) -> _FakeDispatchResult:
        self.commands.append(cmd)
        if self.miss_clicks and cmd.lower().startswith("click "):
            return _FakeDispatchResult(route="gaze_vlm_miss", detail="No UI target found")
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


def test_silent_assistant_long_blink_and_head_angles_loop() -> None:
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
        state_reader=lambda **_kw: snap,
        llm_agent=llm,
        on_display=lambda text, src: displays.append((text, src)),
        clock=lambda: now[0],
    )
    assistant.announce_ready()
    assert "Silent mode active" in displays[-1][0]

    # First long blink with no active proposal safely prepares a proposal without firing blindly
    out1 = assistant.handle_blink(BlinkEvent(BlinkGesture.YES, now[0], 0.45, 1, snap.gaze_xy, source="blink"))
    assert out1.kind == "proposed"
    assert router.commands == []
    assert assistant.current_proposal is not None
    assert assistant.current_proposal.command == "click Send"
    assert assistant.current_proposal.target_xy == (425, 315)
    assert displays[-1][1] == "silent_blink"

    # Head Left -> RECONSIDER rejects "click Send" and asks LLM for next alternative
    now[0] += 1.0
    out2 = assistant.handle_blink(
        BlinkEvent(BlinkGesture.RECONSIDER, now[0], 0.22, 0, snap.gaze_xy, source="head", direction="left", peak_deg=13.0)
    )
    assert out2.kind == "reconsidered"
    assert "click Send" in assistant.rejected_commands
    assert "click Send" in llm.prompts[-1][1]
    assert assistant.current_proposal is not None
    assert assistant.current_proposal.command == "click Attach file"

    # Head Right -> NAVIGATE asks for a navigation action
    now[0] += 1.0
    out3 = assistant.handle_blink(
        BlinkEvent(BlinkGesture.NAVIGATE, now[0], 0.22, 0, snap.gaze_xy, source="head", direction="right", peak_deg=12.5)
    )
    assert out3.kind == "navigate"
    assert assistant.current_proposal is not None
    assert assistant.current_proposal.command == "go to tab Docs"

    # Long blink -> YES confirms and executes the active proposal via VoiceCommandRouter
    now[0] += 1.0
    out4 = assistant.handle_blink(BlinkEvent(BlinkGesture.YES, now[0], 0.45, 1, snap.gaze_xy, source="blink"))
    assert out4.kind == "executed"
    assert router.commands == ["go to tab Docs"]
    assert assistant.current_proposal is None

    # Head Down / Head Up -> direct scroll down / scroll up
    now[0] += 1.0
    out5 = assistant.handle_blink(
        BlinkEvent(BlinkGesture.SCROLL_DOWN, now[0], 0.20, 0, snap.gaze_xy, source="head", direction="down", peak_deg=10.5)
    )
    assert out5.kind == "executed"
    assert router.commands[-1] == "scroll down"

    now[0] += 1.0
    out6 = assistant.handle_blink(
        BlinkEvent(BlinkGesture.SCROLL_UP, now[0], 0.20, 0, snap.gaze_xy, source="head", direction="up", peak_deg=10.0)
    )
    assert out6.kind == "executed"
    assert router.commands[-1] == "scroll up"


def test_silent_assistant_falls_back_to_saved_target_xy_on_gaze_vlm_miss() -> None:
    router = _FakeRouter(miss_clicks=True)
    snap = ScreenStateSnapshot(
        active_app="code",
        window_title="Editor",
        gaze_xy=(410.0, 290.0),
        ui_elements=({"source": "desktop", "label": "Run", "role": "push-button", "x": 412, "y": 292},),
    )
    assistant = SilentBlinkAssistant(router=router, state_reader=lambda **_kw: snap, llm_agent=None)
    prop = assistant.propose(mode="act")
    assert prop.target_xy == (412, 292)

    out = assistant.handle_blink(BlinkEvent(BlinkGesture.YES, 2.0, 0.40, 1, snap.gaze_xy, source="blink"))
    assert out.kind == "executed"
    assert out.dispatch_route == "silent_target_click"
    assert router.pointer.moves == [(412, 292)]
    assert len(router.pointer.clicks) == 1


def test_silent_assistant_skips_unready_provider_without_calling_complete() -> None:
    @dataclass
    class _UnreadyStatus:
        ready: bool = False

    class _OfflineProvider:
        def __init__(self) -> None:
            self.complete_calls = 0
            self.status_calls = 0

        def status(self) -> _UnreadyStatus:
            self.status_calls += 1
            return _UnreadyStatus(ready=False)

        def complete(self, *_a: Any, **_k: Any) -> str:
            self.complete_calls += 1
            raise AssertionError("Should not call complete on offline provider")

    class _WrappedLLM:
        def __init__(self, prov: _OfflineProvider) -> None:
            self.provider = prov

        def complete(self, *_a: Any, **_k: Any) -> str:
            return self.provider.complete()

    prov = _OfflineProvider()
    router = _FakeRouter()
    snap = ScreenStateSnapshot(
        active_app="firefox",
        ui_elements=({"source": "browser", "label": "Home", "role": "link", "x": 100, "y": 80},),
    )
    assistant = SilentBlinkAssistant(
        router=router,
        state_reader=lambda **_kw: snap,
        llm_agent=_WrappedLLM(prov),
    )
    p1 = assistant.propose(mode="act")
    p2 = assistant.propose(mode="navigate")
    assert p1.command == "click Home"
    assert p2.command == "scroll down"
    assert prov.complete_calls == 0
    assert prov.status_calls == 1  # Cached across consecutive calls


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
    assistant = SilentBlinkAssistant(router=router, state_reader=lambda **_kw: snap, llm_agent=None)

    prop = assistant.propose(mode="act")
    assert prop.command == "click Next page"

    recons = assistant.handle_blink(
        BlinkEvent(BlinkGesture.RECONSIDER, 2.0, 0.2, 0, snap.gaze_xy, source="head", direction="left")
    )
    assert recons.proposal is not None and recons.proposal.command == "click Share"

    nav = assistant.handle_blink(
        BlinkEvent(BlinkGesture.NAVIGATE, 3.0, 0.2, 0, snap.gaze_xy, source="head", direction="right")
    )
    assert nav.proposal is not None and nav.proposal.command == "go to tab Calendar"

    yes = assistant.handle_blink(BlinkEvent(BlinkGesture.YES, 4.0, 0.45, 1, snap.gaze_xy, source="blink"))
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
