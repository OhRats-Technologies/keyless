"""Unit tests for Silent Mode (long blink, head-angle L/R/U/D, gaze dwell, and LLM assistant)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from keyless.routing.silent_assistant import (
    ScreenStateSnapshot,
    SilentBlinkAssistant,
    collect_screen_state,
    is_destructive_action,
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
    """Simulate eyes open -> 2+ closed frames for dur_s -> 2 open frames (matching debounce=2)."""
    assert det.update(0.05, 0.05, start_t - 0.04, gaze_xy=gaze_xy) is None
    assert det.update(0.05, 0.05, start_t - 0.02, gaze_xy=gaze_xy) is None
    assert det.update(left, right, start_t, gaze_xy=gaze_xy) is None
    assert det.update(left, right, start_t + 0.02, gaze_xy=gaze_xy) is None
    assert det.update(left, right, start_t + dur_s * 0.5, gaze_xy=gaze_xy) is None
    ev1 = det.update(0.05, 0.05, start_t + dur_s, gaze_xy=gaze_xy)
    if ev1 is not None:
        return ev1
    return det.update(0.05, 0.05, start_t + dur_s + 0.02, gaze_xy=gaze_xy)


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
    """Simulate neutral posture -> 3+ frames at peak (passes median=3) -> 3 frames back at neutral."""
    for dt in (-0.12, -0.08, -0.04):
        assert det.update(base_yaw, base_pitch, start_t + dt, gaze_xy=neutral_gaze) is None
    for frac in (0.0, 0.25, 0.50, 0.75):
        assert det.update(yaw_peak, pitch_peak, start_t + hold_s * frac, gaze_xy=flick_gaze) is None
    for step in range(3):
        ev = det.update(base_yaw, base_pitch, start_t + hold_s + step * 0.02, gaze_xy=neutral_gaze)
        if ev is not None:
            return ev
    return None


def test_tired_rapid_blinking_produces_zero_false_triggers() -> None:
    """Default config disables double-blink so tired/frequent natural blinking never fires."""
    det = BlinkGestureDetector(BlinkGestureConfig())
    for i in range(5):
        t = 1.0 + i * 0.30
        assert _feed_blink(det, t, 0.16) is None
    assert det.update(0.05, 0.05, 4.0) is None


def test_single_frame_blink_glitch_is_ignored_by_debounce() -> None:
    """One corrupt/glitched closed frame must never open a blink or cut one short."""
    det = BlinkGestureDetector(BlinkGestureConfig(debounce_frames=2))
    assert det.update(0.05, 0.05, 0.90) is None
    # Single-frame spike to 0.95 -> ignored
    assert det.update(0.95, 0.95, 1.00) is None
    assert det.is_closed is False
    assert det.update(0.05, 0.05, 1.03) is None

    # Real long blink with a single-frame open drop in the middle -> still fires cleanly at end
    assert det.update(0.90, 0.90, 2.00) is None
    assert det.update(0.90, 0.90, 2.02) is None
    assert det.is_closed is True
    assert det.update(0.05, 0.05, 2.15) is None  # 1-frame open glitch -> stays closed
    assert det.is_closed is True
    assert det.update(0.90, 0.90, 2.18) is None
    assert det.update(0.05, 0.05, 2.38) is None
    ev = det.update(0.05, 0.05, 2.40)
    assert ev is not None and ev.gesture is BlinkGesture.YES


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


def test_single_frame_corrupt_head_pose_spike_is_rejected_by_median_filter() -> None:
    """A 1-frame corrupt JPEG pose spike of +25deg must not trigger a head flick."""
    det = HeadGestureDetector(HeadGestureConfig(median_window=3))
    for i in range(5):
        assert det.update(0.0, 0.0, i * 0.03) is None
    assert det.update(25.0, 0.0, 0.20) is None
    assert det.is_active is False
    for i in range(5):
        assert det.update(0.0, 0.0, 0.23 + i * 0.03) is None


def test_60hz_smooth_head_turn_is_not_swallowed_by_baseline() -> None:
    """Regression test: a realistic 60Hz smooth ramp turn of 9 deg over 0.35s must trigger."""
    det = HeadGestureDetector(HeadGestureConfig())
    t = 0.0
    dt = 1.0 / 60.0
    for _ in range(60):
        assert det.update(1.0, -0.5, t, gaze_xy=(500.0, 400.0)) is None
        t += dt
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


def test_gaze_dwell_tracker_respects_hud_deadzone_and_new_regions() -> None:
    tracker = GazeDwellTracker(dwell_ms=900.0, radius_px=130.0, shift_px=110.0, cooldown_ms=1000.0)
    hud_rect = (550.0, 810.0, 820.0, 250.0)

    # Reading the bottom HUD card must never emit a dwell
    assert tracker.update((900.0, 940.0), 0.0, ignore_rect=hud_rect) is None
    assert tracker.update((910.0, 945.0), 1.5, ignore_rect=hud_rect) is None

    # Settling outside the HUD emits cleanly
    assert tracker.update((200.0, 200.0), 2.0, ignore_rect=hud_rect) is None
    assert tracker.update((210.0, 205.0), 2.5, ignore_rect=hud_rect) is None
    emitted = tracker.update((205.0, 200.0), 3.0, ignore_rect=hud_rect)
    assert emitted == (205.0, 200.0)

    # Same spot doesn't spam; new spot triggers after cooldown
    assert tracker.update((210.0, 205.0), 5.0, ignore_rect=hud_rect) is None
    assert tracker.update((700.0, 500.0), 5.1, ignore_rect=hud_rect) is None
    emitted2 = tracker.update((705.0, 495.0), 6.1, ignore_rect=hud_rect)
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
    def __init__(self) -> None:
        self.commands: list[str] = []
        self.pointer = _FakePointer()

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


def test_silent_assistant_preranked_queue_0ms_reconsider_and_locked_dom_click() -> None:
    now = [10.0]
    router = _FakeRouter()
    displays: list[tuple[str, str, dict[str, Any]]] = []
    dom_calls: list[tuple[int, str]] = []

    class _FakeFirefox:
        is_connected = True

        def execute_dom_action(self, dom_id: int, action: str = "click") -> tuple[int, int]:
            dom_calls.append((dom_id, action))
            return (490, 315)

    # Single LLM call returns 2 ranked proposals -> Head Left steps in 0ms with no second LLM call
    llm = _FakeLLM(
        [
            {
                "proposals": [
                    {"summary": "Click 'Reply'", "command": "click Reply", "rationale": "Nearest"},
                    {"summary": "Click 'Attach file'", "command": "click Attach file", "rationale": "Alt"},
                ]
            }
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
            {"source": "browser", "label": "Reply", "role": "button", "x": 425, "y": 315, "dom_id": 11, "dist_px": 7},
            {"source": "browser", "label": "Attach file", "role": "button", "x": 490, "y": 315, "dom_id": 12, "dist_px": 70},
        ),
    )

    assistant = SilentBlinkAssistant(
        router=router,
        state_reader=lambda **_kw: snap,
        llm_agent=llm,
        firefox_bridge=_FakeFirefox(),
        on_display=lambda text, src, meta=None: displays.append((text, src, meta or {})),
        clock=lambda: now[0],
    )

    # Long blink with no active proposal prepares ranked list + publishes target reticle meta
    out1 = assistant.handle_blink(BlinkEvent(BlinkGesture.YES, now[0], 0.40, 1, snap.gaze_xy, source="blink"))
    assert out1.kind == "proposed"
    assert len(llm.prompts) == 1
    assert assistant.current_proposal is not None and assistant.current_proposal.command == "click Reply"
    assert displays[-1][2]["target"]["x"] == 425
    assert displays[-1][2]["alternatives"] == ["Click 'Attach file'", "Click at current gaze"]

    # Head Left -> instant 0ms step to pre-ranked "Attach file" (still only 1 LLM call!)
    now[0] += 1.0
    out2 = assistant.handle_blink(
        BlinkEvent(BlinkGesture.RECONSIDER, now[0], 0.20, 0, snap.gaze_xy, source="head", direction="left")
    )
    assert out2.kind == "reconsidered"
    assert len(llm.prompts) == 1
    assert assistant.current_proposal is not None and assistant.current_proposal.command == "click Attach file"
    assert assistant.current_proposal.dom_id == 12

    # Long blink -> executes via locked Firefox dom_id=12 even if gaze moved down to read HUD
    now[0] += 1.0
    out3 = assistant.handle_blink(BlinkEvent(BlinkGesture.YES, now[0], 0.40, 1, (960.0, 980.0), source="blink"))
    assert out3.kind == "executed"
    assert out3.dispatch_route == "silent_dom_click"
    assert dom_calls == [(12, "click")]
    assert router.commands == []  # Executed directly through locked DOM id


def test_destructive_action_requires_two_step_confirmation_and_head_left_cancels() -> None:
    assert is_destructive_action("click Delete account") is True
    assert is_destructive_action("close window") is True
    assert is_destructive_action("click Next page") is False

    now = [10.0]
    router = _FakeRouter()
    displays: list[tuple[str, str, dict[str, Any]]] = []
    snap = ScreenStateSnapshot(
        active_app="files",
        gaze_xy=(300.0, 300.0),
        ui_elements=(
            {"source": "desktop", "label": "Delete", "role": "push-button", "x": 305, "y": 305},
            {"source": "desktop", "label": "Cancel", "role": "push-button", "x": 390, "y": 305},
        ),
    )
    assistant = SilentBlinkAssistant(
        router=router,
        state_reader=lambda **_kw: snap,
        llm_agent=None,
        on_display=lambda text, src, meta=None: displays.append((text, src, meta or {})),
        clock=lambda: now[0],
    )

    prop = assistant.propose(mode="act")
    assert prop.destructive is True

    # First long blink must ARM confirmation, not execute!
    now[0] += 1.0
    arm = assistant.handle_blink(BlinkEvent(BlinkGesture.YES, now[0], 0.40, 1, snap.gaze_xy, source="blink"))
    assert arm.kind == "confirm"
    assert router.pointer.clicks == []
    assert displays[-1][2]["mode"] == "confirm"

    # Passive dwell must not overwrite an armed confirmation
    assert assistant.handle_dwell((900.0, 200.0)).kind == "noop"

    # Head Left cancels confirmation and moves to the safe "Cancel" button
    now[0] += 1.0
    cancelled = assistant.handle_blink(
        BlinkEvent(BlinkGesture.RECONSIDER, now[0], 0.20, 0, snap.gaze_xy, source="head", direction="left")
    )
    assert cancelled.kind == "reconsidered"
    assert cancelled.proposal is not None and cancelled.proposal.command == "click Cancel"

    # Now re-propose Delete and confirm with two deliberate long blinks
    assistant.propose(mode="act", reset_rejections=True)
    now[0] += 1.0
    assert assistant.handle_blink(BlinkEvent(BlinkGesture.YES, now[0], 0.40, 1, snap.gaze_xy)).kind == "confirm"
    now[0] += 1.0
    confirmed = assistant.handle_blink(BlinkEvent(BlinkGesture.YES, now[0], 0.40, 1, snap.gaze_xy))
    assert confirmed.kind == "executed"
    assert router.pointer.moves == [(305, 305)]
    assert len(router.pointer.clicks) == 1


def test_locked_atspi_invoke_executes_desktop_button_directly() -> None:
    invoked: list[tuple[str, str]] = []

    class _FakeAtspi:
        def _invoke(self, node_id: str, action: str = "click") -> bool:
            invoked.append((node_id, action))
            return True

    router = _FakeRouter()
    snap = ScreenStateSnapshot(
        active_app="code",
        gaze_xy=(410.0, 290.0),
        ui_elements=(
            {"source": "desktop", "label": "Run", "role": "push-button", "x": 412, "y": 292, "w": 60, "h": 28, "node_id": "n-42"},
        ),
    )
    assistant = SilentBlinkAssistant(
        router=router,
        state_reader=lambda **_kw: snap,
        desktop_atspi=_FakeAtspi(),
    )
    prop = assistant.propose(mode="act")
    assert prop.node_id == "n-42"
    assert prop.target_size == (60, 28)

    out = assistant.handle_blink(BlinkEvent(BlinkGesture.YES, 2.0, 0.40, 1, snap.gaze_xy, source="blink"))
    assert out.kind == "executed"
    assert out.dispatch_route == "silent_atspi_click"
    assert invoked == [("n-42", "click")]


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
    assert prov.status_calls == 1


def test_dwell_keeps_active_proposal_when_gaze_stays_near_target() -> None:
    now = [1.0]
    calls = [0]
    snap = ScreenStateSnapshot(
        active_app="firefox",
        gaze_xy=(500.0, 300.0),
        ui_elements=({"source": "browser", "label": "Play", "role": "button", "x": 505, "y": 305},),
    )

    def _read(**_kw: Any) -> ScreenStateSnapshot:
        calls[0] += 1
        return snap

    assistant = SilentBlinkAssistant(
        router=_FakeRouter(),
        state_reader=_read,
        clock=lambda: now[0],
        dwell_replace_distance_px=240.0,
    )
    assistant.propose(mode="act")
    assert calls[0] == 1

    # Minor gaze drift near the same target -> keep proposal without re-querying
    now[0] += 1.5
    assert assistant.handle_dwell((560.0, 340.0)).kind == "noop"
    assert calls[0] == 1

    # Looking across the screen (>240px away) refreshes the proposal
    now[0] += 1.5
    assert assistant.handle_dwell((1200.0, 600.0)).kind == "proposed"
    assert calls[0] == 2


def test_collect_screen_state_uses_real_atspi_cx_cy_filters_containers_and_gates_firefox() -> None:
    @dataclass
    class _DesktopNode:
        node_id: str
        role: str
        name: str
        cx: int
        cy: int
        w: int
        h: int
        is_clickable: bool = True
        is_editable: bool = False

    class _FakeAtspi:
        def __init__(self, app: str) -> None:
            self.app = app

        def get_active_window_info(self) -> tuple[str, str]:
            return (self.app, "Window")

        def scan_active_window(self, max_nodes: int = 100) -> list[_DesktopNode]:
            return [
                _DesktopNode("root", "panel", "Desktop Root", 960, 540, 1920, 1080),  # Giant container -> filtered
                _DesktopNode("zero", "label", "Hidden", 0, 0, 0, 0),  # Invisible -> filtered
                _DesktopNode("n1", "push-button", "Explorer", 40, 200, 80, 32),
                _DesktopNode("n2", "push-button", "Run", 500, 100, 64, 28),
            ]

    @dataclass
    class _DomCand:
        dom_id: int
        tag: str
        role: str
        primary_label: str
        screen_x: int
        screen_y: int
        gaze_dist_px: float

    class _FakeFirefox:
        is_connected = True

        def __init__(self) -> None:
            self.dom_calls: list[tuple[Any, ...]] = []

        def get_active_tab(self) -> Any:
            return None

        def list_tabs(self) -> list[Any]:
            return []

        def get_dom_candidates(self, *args: Any) -> list[_DomCand]:
            self.dom_calls.append(args)
            return [_DomCand(7, "button", "button", "Compose", 495, 105, 8.0)]

    # Non-Firefox active app: Firefox DOM should NOT be injected into VS Code targets
    ff = _FakeFirefox()
    snap_code = collect_screen_state(
        gaze_xy=(490.0, 110.0),
        desktop_atspi=_FakeAtspi("code"),
        firefox_bridge=ff,
        monitor_rect=(0, 0, 1920, 1080),
    )
    assert ff.dom_calls == []
    assert [el["label"] for el in snap_code.ui_elements] == ["Run", "Explorer"]
    assert snap_code.ui_elements[0]["x"] == 500
    assert snap_code.ui_elements[0]["y"] == 100
    assert snap_code.ui_elements[0]["w"] == 64
    assert snap_code.ui_elements[0]["node_id"] == "n2"

    # Firefox active app: monitor_rect is passed through and DOM element gets dom_id
    snap_ff = collect_screen_state(
        gaze_xy=(490.0, 110.0),
        desktop_atspi=_FakeAtspi("firefox"),
        firefox_bridge=ff,
        monitor_rect=(1920, 0, 1920, 1080),
    )
    assert ff.dom_calls == [(490.0, 110.0, 1920, 0, 1920, 1080)]
    assert snap_ff.ui_elements[0]["label"] == "Compose"
    assert snap_ff.ui_elements[0]["dom_id"] == 7
