"""Contract tests for the typesafe vocabulary registry and spatial region relevance."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from keyless.config.vocabulary import DEFAULT_VOCABULARY, VocabularyRegistry
from keyless.gaze.candidates import Candidate
from keyless.input.pointer import DryRunPointerBackend
from keyless.routing.dispatcher import VoiceCommandRouter
from keyless.routing.parsing import normalize_command
from keyless.targeting.ladder import Tier
from keyless.targeting.resolve import Evidence, TargetRequest, resolve_targets
from keyless.targeting.scoring import keyword_scores, spatial_relevance


def test_vocabulary_registry_is_frozen_and_typesafe() -> None:
    assert isinstance(DEFAULT_VOCABULARY, VocabularyRegistry)
    with pytest.raises((TypeError, AttributeError)):
        DEFAULT_VOCABULARY.commands.web_shortcuts["evil"] = "https://example.com"  # type: ignore[index]
    with pytest.raises((TypeError, AttributeError)):
        DEFAULT_VOCABULARY.targeting.spoken_letter_map["x"] = "y"  # type: ignore[index]


def test_spatial_relevance_prefers_nearby_duplicate_three_dots_over_top_right() -> None:
    sidebar_dots = Candidate(
        id="ax-sidebar-dots",
        bbox=(244, 490, 36, 36),  # center (262, 508)
        role="push button",
        text="Open menu for conversation actions.",
        source="ax",
        confidence=1.0,
    )
    top_right_dots = Candidate(
        id="ax-top-right-dots",
        bbox=(1422, 134, 36, 36),  # center (1440, 152)
        role="push button",
        text="Open menu for conversation actions.",
        source="ax",
        confidence=1.0,
    )
    unique_settings = Candidate(
        id="ax-settings",
        bbox=(20, 820, 120, 36),  # center (80, 838)
        role="push button",
        text="Settings",
        source="ax",
        confidence=1.0,
    )
    ev = Evidence(candidates=(top_right_dots, sidebar_dots, unique_settings))

    # 1. Hovering on sidebar row at (144, 508): "three dots" picks sidebar (262, 508)
    ranked_sidebar = resolve_targets(TargetRequest("hover", "three dots"), (144.0, 508.0), ev)
    assert ranked_sidebar and ranked_sidebar[0].candidate.id == "ax-sidebar-dots"
    assert ranked_sidebar[0].tier is Tier.ACCESSIBILITY

    # 2. Hovering near top-right at (1360, 180): "three dots" picks top-right (1440, 152)
    ranked_top = resolve_targets(TargetRequest("hover", "three dots"), (1360.0, 180.0), ev)
    assert ranked_top and ranked_top[0].candidate.id == "ax-top-right-dots"

    # 3. Unique exact target across the screen still resolves cleanly despite far distance
    ranked_unique = resolve_targets(TargetRequest("click", "Settings"), (1360.0, 180.0), ev)
    assert ranked_unique and ranked_unique[0].candidate.id == "ax-settings"

    # 4. Monotonic distance decay
    assert spatial_relevance(0.0) > spatial_relevance(120.0) > spatial_relevance(300.0) > spatial_relevance(1300.0)


def test_hover_context_anchors_subsequent_three_dots_command() -> None:
    @dataclass
    class _Node:
        node_id: str
        role: str
        name: str
        cx: int
        cy: int
        w: int
        h: int

    class _GeminiAx:
        available = True

        def get_active_window_info(self) -> tuple[str, str]:
            return ("Google Chrome", "Gemini")

        def scan_active_window(self, max_nodes: int = 240) -> list[_Node]:
            return [
                _Node("ax-top", "push button", "Open menu for conversation actions.", 1440, 152, 36, 36),
                _Node("ax-row", "link", "Desafio Matematico Vascaino", 144, 508, 220, 32),
                _Node("ax-side", "push button", "Open menu for conversation actions.", 262, 508, 36, 36),
            ]

    class _GeminiTargeting:
        def __init__(self) -> None:
            self.dom_bridge = None
            self.desktop_atspi = _GeminiAx()
            self.screen_w = 1440
            self.screen_h = 900

        def active_app_name(self) -> str:
            return "Google Chrome"

        def discard_pending(self) -> None:
            return None

        def is_browser_focused(self) -> bool:
            return True

        def monitor_rect(self, x: float, y: float) -> tuple[int, int, int, int]:
            return (0, 0, 1440, 900)

        def resolve(self, req: TargetRequest, anchor: tuple[float, float], *, has_live_gaze: bool = True):
            cands = tuple(
                Candidate(n.node_id, (n.cx - n.w // 2, n.cy - n.h // 2, n.w, n.h), n.role, n.name, "ax", 1.0)
                for n in self.desktop_atspi.scan_active_window()
            )
            return resolve_targets(req, anchor, Evidence(candidates=cands))

    ptr = DryRunPointerBackend(1440, 900)
    router = VoiceCommandRouter(ptr, targeting=_GeminiTargeting())  # type: ignore[arg-type]

    r1 = router.dispatch("Hover over Desafio Matematico.")
    assert r1.route == "gaze_vlm_click" and ptr.last_abs == (144.0, 508.0)

    # Next command inherits the live pointer position (144, 508) as its spatial anchor
    r2 = router.dispatch("Hover over the three dots.")
    assert r2.route == "gaze_vlm_click"
    assert ptr.last_abs == (262.0, 508.0), f"Expected sidebar 3-dots (262, 508), got {ptr.last_abs}"


def test_self_correction_and_dangling_preposition_guard() -> None:
    from keyless.routing.commands import FocusApp, Scroll, Unmatched
    from keyless.routing.parsing import parse_command

    # False-start self-corrections
    assert parse_command("Click on open YouTube.") == FocusApp("YouTube")
    assert parse_command("Click - open YouTube") == FocusApp("YouTube")
    assert parse_command("Hover over scroll down") == parse_command("scroll down")
    assert parse_command("Click on settings, I mean open YouTube") == FocusApp("YouTube")
    assert isinstance(parse_command("Scroll up, no, scroll down"), Scroll)

    # Real UI label "Click on Open sidebar" still resolves to a sidebar click
    res_sb = parse_command("Click on Open sidebar")
    assert getattr(res_sb, "target_query", "") == "open sidebar"

    # Dangling prepositions ("Click on uh") must NOT search for a button named "on"
    assert isinstance(parse_command("Click on uh"), Unmatched)
    assert isinstance(parse_command("Click on"), Unmatched)


def test_cua_pointer_scroll_uses_live_mouse_position_not_stale_pos() -> None:
    from keyless.platform.cua.pointer import CuaDriverPointerBackend

    class _FakeNative(DryRunPointerBackend):
        def __init__(self) -> None:
            super().__init__(1440, 900)
            self.live_xy: tuple[float, float] = (700.0, 500.0)

        def current_position(self) -> tuple[float, float] | None:
            return self.live_xy

    class _FakeDriver:
        running = True

        def __init__(self) -> None:
            self.calls: list[tuple[str, dict]] = []

        def start(self) -> None:
            pass

        def stop(self) -> None:
            pass

        def call(self, tool: str, args: dict, timeout_s: float = 30.0) -> dict:
            self.calls.append((tool, args))
            if tool == "get_screen_size":
                return {"structured": {"scale_factor": 2.0}}
            return {"isError": False}

    native = _FakeNative()
    driver = _FakeDriver()
    cua = CuaDriverPointerBackend(native, driver=driver)  # type: ignore[arg-type]

    # Earlier voice click moved to the Subscriptions tab at (1228, 53)
    cua.move_absolute(1228.0, 53.0)
    # User then physically moved their mouse to the YouTube feed at (720, 480)
    native.live_xy = (720.0, 480.0)
    cua.scroll(dy=-4)
    # Non-gaze scroll uses fast native wheel without cua cursor-warping RPCs
    assert native.scrolls == [(0, -4)]
    assert not [args for tool, args in driver.calls if tool == "scroll"]

    # When eye gaze is active, cua-driver scrolls at the eye-gaze coordinates
    cua.note_gaze_position(720.0, 480.0)
    cua.scroll(dy=-4)
    scroll_calls = [args for tool, args in driver.calls if tool == "scroll"]
    assert len(scroll_calls) == 1
    assert scroll_calls[0]["x"] == 1440.0 and scroll_calls[0]["y"] == 960.0


def test_ax_press_click_does_not_steal_hardware_mouse() -> None:
    @dataclass
    class _Node:
        node_id: str
        role: str
        name: str
        cx: int
        cy: int
        w: int
        h: int

    class _InvokeAx:
        available = True

        def __init__(self) -> None:
            self.invoked: list[str] = []

        def get_active_window_info(self) -> tuple[str, str]:
            return ("Google Chrome", "YouTube")

        def invoke(self, node_id: str, action: str = "click") -> bool:
            self.invoked.append(node_id)
            return True

    ax = _InvokeAx()

    class _Targeter:
        dom_bridge = None
        desktop_atspi = ax
        screen_w = 1440
        screen_h = 900

        def active_app_name(self) -> str:
            return "Google Chrome"

        def discard_pending(self) -> None:
            return None

        def is_browser_focused(self) -> bool:
            return True

        def monitor_rect(self, x: float, y: float) -> tuple[int, int, int, int]:
            return (0, 0, 1440, 900)

        def resolve(self, req: TargetRequest, anchor: tuple[float, float], *, has_live_gaze: bool = True):
            c = Candidate("ax-1", (1180, 32, 96, 41), "radio button", "Subscriptions", "ax", 1.0)
            return resolve_targets(req, anchor, Evidence(candidates=(c,)))

    ptr = DryRunPointerBackend(1440, 900)
    ptr.last_abs = (700.0, 500.0)
    router = VoiceCommandRouter(ptr, targeting=_Targeter())  # type: ignore[arg-type]

    res = router.dispatch("Click on Subscriptions.")
    assert res.route == "gaze_vlm_click"
    assert ax.invoked == ["ax-1"]
    # Hardware pointer was NOT warped away from (700, 500)
    assert ptr.last_abs == (700.0, 500.0)


def test_conversational_preamble_does_not_hide_a_browser_goal():
    assert normalize_command("Now, can you open YouTube") == "open youtube"
    assert normalize_command("So, could you play Cocomelon on YouTube") == (
        "play cocomelon on youtube"
    )
