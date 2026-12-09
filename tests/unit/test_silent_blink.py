"""Unit tests for LLM-only Silent Mode & Voice Routing (long blink, head L/R/U/D, gaze dwell)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from keyless.gaze.channel import (
    FACE_SHM_SIZE,
    FACE_STATE_LAYOUT,
    FLAG_FACE_DETECTED,
    SharedFaceReader,
    SharedFaceWriter,
)
from keyless.input.pointer import DryRunPointerBackend
from keyless.platform.keys import BUTTON_LEFT
from keyless.routing.dispatcher import VoiceCommandRouter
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
    dt = 0.016
    assert det.update(0.05, 0.05, start_t - 2 * dt, gaze_xy=gaze_xy) is None
    assert det.update(0.05, 0.05, start_t - dt, gaze_xy=gaze_xy) is None
    assert det.update(left, right, start_t, gaze_xy=gaze_xy) is None
    assert det.update(left, right, start_t + dt, gaze_xy=gaze_xy) is None
    assert det.update(left, right, start_t + dur_s * 0.5, gaze_xy=gaze_xy) is None
    assert det.update(0.05, 0.05, start_t + dur_s, gaze_xy=gaze_xy) is None
    return det.update(0.05, 0.05, start_t + dur_s + dt, gaze_xy=gaze_xy)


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
    dt = 0.02
    for k in range(3):
        assert det.update(base_yaw, base_pitch, start_t - (3 - k) * dt, gaze_xy=neutral_gaze) is None
    assert det.update(yaw_peak, pitch_peak, start_t, gaze_xy=flick_gaze) is None
    assert det.update(yaw_peak, pitch_peak, start_t + dt, gaze_xy=flick_gaze) is None
    assert det.update(yaw_peak, pitch_peak, start_t + hold_s * 0.5, gaze_xy=flick_gaze) is None
    ev = det.update(base_yaw, base_pitch, start_t + hold_s, gaze_xy=neutral_gaze)
    if ev is not None:
        return ev
    return det.update(base_yaw, base_pitch, start_t + hold_s + dt, gaze_xy=neutral_gaze)


def test_tired_rapid_blinking_produces_zero_false_triggers() -> None:
    det = BlinkGestureDetector(BlinkGestureConfig())
    for i in range(5):
        assert _feed_blink(det, 1.0 + i * 0.32, 0.14) is None
    assert det.update(0.05, 0.05, 4.0) is None


def test_single_frame_corrupt_blink_spike_is_debounced() -> None:
    det = BlinkGestureDetector(BlinkGestureConfig(debounce_frames=2))
    assert det.update(0.05, 0.05, 0.0) is None
    assert det.update(0.95, 0.95, 0.02) is None
    assert det.update(0.05, 0.05, 0.04) is None
    assert not det.is_closed


def test_long_blink_emits_yes_immediately_on_release() -> None:
    det = BlinkGestureDetector(BlinkGestureConfig())
    ev = _feed_blink(det, 1.0, 0.35, gaze_xy=(640.0, 320.0))
    assert ev is not None
    assert ev.gesture is BlinkGesture.YES
    assert ev.source == "blink"
    assert ev.gaze_xy == (640.0, 320.0)


def test_off_axis_asymmetric_bilateral_blink_triggers_yes_while_wink_ignored() -> None:
    det = BlinkGestureDetector(BlinkGestureConfig(require_both_eyes=True))
    ev = _feed_blink(det, 1.0, 0.35, left=0.62, right=0.34)
    assert ev is not None and ev.gesture is BlinkGesture.YES
    det2 = BlinkGestureDetector(BlinkGestureConfig(require_both_eyes=True))
    assert _feed_blink(det2, 1.0, 0.45, left=0.95, right=0.05) is None


def test_60hz_smooth_head_turn_and_median_spike_filter() -> None:
    det = HeadGestureDetector(HeadGestureConfig())
    t = 0.0
    dt = 1.0 / 60.0
    for _ in range(60):
        assert det.update(1.0, -0.5, t, gaze_xy=(500.0, 400.0)) is None
        t += dt
    assert det.update(45.0, -0.5, t, gaze_xy=(500.0, 400.0)) is None
    t += dt
    assert det.update(1.0, -0.5, t, gaze_xy=(500.0, 400.0)) is None
    t += dt
    assert not det.is_active

    fired: list[BlinkEvent] = []
    for i in range(1, 21):
        ev = det.update(1.0 + 9.0 * (i / 20.0), -0.5, t, gaze_xy=(200.0, 400.0))
        if ev is not None:
            fired.append(ev)
        t += dt
    for _ in range(6):
        ev = det.update(10.0, -0.5, t, gaze_xy=(200.0, 400.0))
        if ev is not None:
            fired.append(ev)
        t += dt
    for i in range(1, 19):
        ev = det.update(10.0 - 9.0 * (i / 18.0), -0.5, t, gaze_xy=(500.0, 400.0))
        if ev is not None:
            fired.append(ev)
        t += dt
    assert len(fired) == 1
    assert fired[0].gesture is BlinkGesture.RECONSIDER
    assert fired[0].direction == "left"


def test_head_left_right_up_down_and_sustained_posture() -> None:
    det = HeadGestureDetector(HeadGestureConfig())
    for k in range(3):
        assert det.update(2.0, -1.0, k * 0.02, gaze_xy=(600.0, 350.0)) is None

    ev_l = _feed_head_flick(det, 1.0, 12.0, -1.0, base_yaw=2.0, base_pitch=-1.0)
    assert ev_l is not None and ev_l.gesture is BlinkGesture.RECONSIDER
    ev_r = _feed_head_flick(det, 2.5, -8.5, -1.0, base_yaw=2.0, base_pitch=-1.0)
    assert ev_r is not None and ev_r.gesture is BlinkGesture.NAVIGATE
    ev_u = _feed_head_flick(det, 4.0, 2.0, 7.0, base_yaw=2.0, base_pitch=-1.0)
    assert ev_u is not None and ev_u.gesture is BlinkGesture.SCROLL_UP
    ev_d = _feed_head_flick(det, 5.5, 2.0, -9.0, base_yaw=2.0, base_pitch=-1.0)
    assert ev_d is not None and ev_d.gesture is BlinkGesture.SCROLL_DOWN


def test_gaze_dwell_ignores_hud_dead_zone() -> None:
    tracker = GazeDwellTracker(dwell_ms=900.0, radius_px=130.0, shift_px=110.0, cooldown_ms=1000.0)
    hud_rect = (550.0, 820.0, 820.0, 260.0)
    assert tracker.update((900.0, 950.0), 0.0, ignore_rect=hud_rect) is None
    assert tracker.update((900.0, 950.0), 1.5, ignore_rect=hud_rect) is None
    assert tracker.update((300.0, 300.0), 2.0, ignore_rect=hud_rect) is None
    assert tracker.update((305.0, 305.0), 3.0, ignore_rect=hud_rect) == (305.0, 305.0)


def test_shared_face_sidecar_round_trip() -> None:
    writer = SharedFaceWriter(shm_name="kk_test_face_roundtrip")
    try:
        writer.write(-11.25, 6.5, 1.0, 0.85, 0.82, FLAG_FACE_DETECTED, timestamp_ns=98765)
        reader = SharedFaceReader(shm_name=writer.shm_name)
        try:
            st = reader.read()
        finally:
            reader.close()
    finally:
        writer.close(unlink=True)
    assert FACE_STATE_LAYOUT.size == FACE_SHM_SIZE
    assert st is not None
    assert abs(st.yaw_deg - (-11.25)) < 1e-6
    assert abs(st.pitch_deg - 6.5) < 1e-6


class _FakeLLM:
    def __init__(self, responses: list[dict[str, Any]]) -> None:
        self._responses = list(responses)
        self.calls = 0
        self.routed_utterances: list[str] = []

    def complete(self, system: str, user: str, json_mode: bool = False) -> str:
        assert json_mode is True
        self.calls += 1
        return json.dumps(self._responses.pop(0))

    def route_voice_intent(self, transcript: str, **_kwargs: Any) -> dict[str, Any]:
        self.routed_utterances.append(transcript)
        self.calls += 1
        return dict(self._responses.pop(0))


def test_silent_assistant_is_100_percent_llm_driven_with_element_id_and_destructive_flag() -> None:
    now = [10.0]
    pointer = DryRunPointerBackend(1920, 1080)
    router = VoiceCommandRouter(pointer)
    displays: list[tuple[str, str, dict[str, Any]]] = []
    llm = _FakeLLM(
        [
            {
                "proposals": [
                    {
                        "summary": "Delete draft",
                        "destructive": True,
                        "action": {"intent": "click_target", "element_id": 1, "target": "Delete draft", "button": "left"},
                    },
                    {
                        "summary": "Save draft",
                        "destructive": False,
                        "action": {"intent": "click_target", "element_id": 2, "target": "Save draft", "button": "left"},
                    },
                ]
            }
        ]
    )
    snap = ScreenStateSnapshot(
        active_app="Google Chrome",
        window_title="Compose - Mail",
        gaze_xy=(420.0, 310.0),
        browser_title="Compose",
        open_tabs=("Compose", "Calendar"),
        ui_elements=(
            {"source": "browser", "label": "Delete draft", "role": "button", "x": 425, "y": 315, "dist_px": 7},
            {"source": "browser", "label": "Save draft", "role": "button", "x": 510, "y": 315, "dist_px": 90},
        ),
    )

    assistant = SilentBlinkAssistant(
        router=router,
        state_reader=lambda **_kw: snap,
        llm_agent=llm,
        on_display=lambda text, src, meta: displays.append((text, src, meta)),
        clock=lambda: now[0],
    )

    # First long blink queries LLM and prepares proposal #1 (marked destructive by the LLM)
    out1 = assistant.handle_blink(BlinkEvent(BlinkGesture.YES, now[0], 0.35, 1, snap.gaze_xy))
    assert out1.kind == "proposed"
    assert llm.calls == 1
    assert assistant.current_proposal is not None
    assert assistant.current_proposal.destructive is True
    assert assistant.current_proposal.element_id == 1

    # Second long blink on LLM-flagged destructive action arms two-step confirm
    now[0] += 1.0
    out_confirm = assistant.handle_blink(BlinkEvent(BlinkGesture.YES, now[0], 0.35, 1, snap.gaze_xy))
    assert out_confirm.kind == "confirm"
    assert pointer.clicks == []

    # Head Left cancels confirm and steps to LLM proposal #2 ("Save draft") in 0ms
    now[0] += 1.0
    out_next = assistant.handle_blink(
        BlinkEvent(BlinkGesture.RECONSIDER, now[0], 0.2, 0, snap.gaze_xy, source="head", direction="left")
    )
    assert out_next.kind == "reconsidered"
    assert llm.calls == 1
    assert assistant.current_proposal is not None
    assert assistant.current_proposal.element_id == 2
    assert assistant.current_proposal.target_xy == (510, 315)

    # Long blink executes locked coordinate click for element_id=2
    now[0] += 1.0
    out_exec = assistant.handle_blink(BlinkEvent(BlinkGesture.YES, now[0], 0.35, 1, snap.gaze_xy))
    assert out_exec.kind == "executed"
    assert out_exec.dispatch_route == "silent_target_click"
    assert pointer.last_abs == (510.0, 315.0)
    assert pointer.clicks == [BUTTON_LEFT]


def test_silent_assistant_without_llm_reports_unavailable_without_heuristics() -> None:
    pointer = DryRunPointerBackend(1920, 1080)
    router = VoiceCommandRouter(pointer)
    displays: list[tuple[str, str, dict[str, Any]]] = []
    snap = ScreenStateSnapshot(
        active_app="Google Chrome",
        ui_elements=({"source": "browser", "label": "Next", "role": "button", "x": 100, "y": 100},),
    )
    assistant = SilentBlinkAssistant(
        router=router,
        state_reader=lambda **_kw: snap,
        llm_agent=None,
        on_display=lambda text, src, meta: displays.append((text, src, meta)),
    )
    assert assistant.propose(mode="act") is None
    assert displays[-1][2]["mode"] == "error"
    assert pointer.clicks == []


def test_voice_router_routes_everything_through_llm_only() -> None:
    pointer = DryRunPointerBackend(1920, 1080)
    # Without an LLM, no heuristic parser executes commands
    no_llm_router = VoiceCommandRouter(pointer, llm_agent=None)
    res_no_llm = no_llm_router.dispatch("scroll down")
    assert res_no_llm.route == "llm_unavailable"
    assert pointer.scrolls == []

    # With an LLM, natural language routes directly through route_voice_intent -> structured Command
    llm = _FakeLLM(
        [
            {"actions": [{"intent": "type_text", "text": "hello world"}, {"intent": "key_press", "key": "enter"}]},
            {"intent": "scroll", "direction": "down", "amount": "normal"},
        ]
    )
    router = VoiceCommandRouter(pointer, llm_agent=llm)  # type: ignore[arg-type]
    r1 = router.dispatch("could you please write hello world and hit send")
    assert "type:" in r1.detail and "enter" in r1.detail
    assert pointer.typed_texts == ["hello world"]
    assert ("ENTER",) in pointer.combos

    r2 = router.dispatch("move down the page a bit")
    assert r2.route == "scroll"
    assert len(pointer.scrolls) == 1


def test_collect_screen_state_handles_desktop_cx_cy_and_chrome_dom() -> None:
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

    class _FakeAx:
        available = True

        def get_active_window_info(self) -> tuple[str, str]:
            return ("Google Chrome", "GitHub")

        def scan_active_window(self, max_nodes: int = 100) -> list[_DesktopNode]:
            return [
                _DesktopNode("n0", "panel", "Root", 960, 540, 1920, 1080),
                _DesktopNode("n1", "push-button", "Close", 1880, 20, 24, 24),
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
        is_editable: bool = False

    class _FakeBridge:
        is_connected = True

        def get_active_tab(self):
            return type("Tab", (), {"url": "https://github.com", "title": "GitHub"})()

        def list_tabs(self):
            return [type("Tab", (), {"title": "GitHub"})(), type("Tab", (), {"title": "Docs"})()]

        def get_dom_candidates(self, gx, gy, mon_x=0, mon_y=0, mon_w=0, mon_h=0):
            return [_DomCand(42, "button", "button", "Pull requests", 410, 180, 12.0)]

    snap = collect_screen_state(
        gaze_xy=(400.0, 185.0),
        desktop_atspi=_FakeAx(),
        browser_bridge=_FakeBridge(),
        monitor_rect=(0, 0, 1920, 1080),
    )
    assert snap.active_app == "Google Chrome"
    assert snap.open_tabs == ("GitHub", "Docs")
    assert snap.ui_elements[0]["label"] == "Pull requests"
    assert snap.ui_elements[0]["dom_id"] == 42
    assert snap.ui_elements[1]["label"] == "Close"
    assert snap.ui_elements[1]["x"] == 1880 and snap.ui_elements[1]["node_id"] == "n1"
