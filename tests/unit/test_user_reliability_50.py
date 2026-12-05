"""51-case everyday user reliability + Hex-style filler regression suite."""

from __future__ import annotations

from dataclasses import dataclass

import pytest

from keyless.gaze.candidates import Candidate
from keyless.input.pointer import DryRunPointerBackend
from keyless.models.d1_system1 import SystemOneRouteDecision
from keyless.routing.commands import Empty, Unmatched
from keyless.routing.dispatcher import VoiceCommandRouter
from keyless.routing.filler import strip_command_wrappers, strip_hesitations
from keyless.routing.parsing import parse_command
from keyless.targeting.ladder import Tier
from keyless.targeting.resolve import RankedTarget


@dataclass
class _Node:
    node_id: str
    role: str
    name: str
    cx: int
    cy: int
    w: int
    h: int


class _FakeAx:
    available = True

    def get_active_window_info(self) -> tuple[str, str]:
        return ("Google Chrome", "Gemini")

    def focus_window(self, q: str) -> bool:
        installed = {
            "google chrome",
            "chrome",
            "terminal",
            "finder",
            "slack",
            "visual studio code",
            "vscode",
            "notes",
            "spotify",
            "safari",
        }
        return q.strip().lower() in installed

    def scan_active_window(self, max_nodes: int = 240) -> list[_Node]:
        return [
            _Node("ax-1", "push button", "Back", 20, 96, 36, 34),
            _Node("ax-2", "push button", "Forward", 56, 96, 36, 34),
            _Node("ax-3", "push button", "Reload", 92, 96, 36, 34),
            _Node("ax-4", "push button", "New Tab", 1278, 53, 28, 41),
            _Node("ax-5", "text", "Search", 420, 96, 400, 34),
            _Node("ax-6", "push button", "Settings", 40, 220, 120, 36),
            _Node("ax-7", "push button", "Home", 40, 140, 120, 36),
            _Node("ax-8", "push button", "Sign in", 1200, 140, 90, 36),
            _Node("ax-9", "push button", "Close sidebar", 262, 146, 36, 36),
        ]


class _FakeTargeting:
    def __init__(self) -> None:
        self.dom_bridge = None
        self.desktop_atspi = _FakeAx()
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

    def resolve(self, req, gaze, *, has_live_gaze: bool = True) -> list[RankedTarget]:  # type: ignore[no-untyped-def]
        q = req.query.lower()
        for n in self.desktop_atspi.scan_active_window():
            if q in n.name.lower() or n.name.lower() in q:
                c = Candidate(
                    n.node_id,
                    (n.cx - n.w // 2, n.cy - n.h // 2, n.w, n.h),
                    n.role,
                    n.name,
                    "ax",
                    1.0,
                )
                return [RankedTarget(c, 95.0, Tier.ACCESSIBILITY)]
        return []


class _ChatterRejectSystemOne:
    available = True
    chatter_threshold = 0.85

    def route_voice(self, transcript: str, *, active_app: str = "") -> SystemOneRouteDecision:
        return SystemOneRouteDecision(is_command=0.12, intent="ignore", intent_confidence=0.90)


def test_hex_style_hesitation_stripping_preserves_real_words() -> None:
    assert strip_hesitations("Um, open YouTube.") == "Open YouTube."
    assert strip_hesitations("Bring an umbrella ahead of the error in the ER, uh-huh.") == (
        "Bring an umbrella ahead of the error in the ER, uh-huh."
    )
    assert strip_command_wrappers("Hey, um, can you open Google in a new tab please?") == (
        "open Google in a new tab?"
    )


EVERYDAY_CASES: list[tuple[str, set[str]]] = [
    ("Open YouTube.", {"open_url"}),
    ("Open Google in a new tab.", {"open_url"}),
    ("Uh, open YouTube please.", {"open_url"}),
    ("Can you open GitHub?", {"open_url"}),
    ("Go to reddit.com", {"open_url"}),
    ("Open Gmail in a new tab", {"open_url"}),
    ("Hey, open Terminal", {"os_window_switch"}),
    ("Switch to Slack", {"os_window_switch"}),
    ("Open VS Code", {"os_window_switch"}),
    ("Um, open Finder", {"os_window_switch"}),
    ("Open a new tab.", {"deterministic"}),
    ("Uh, new tab please.", {"deterministic"}),
    ("Close this tab.", {"deterministic"}),
    ("Go to the next tab.", {"deterministic"}),
    ("Switch to the previous tab.", {"deterministic"}),
    ("Refresh the page.", {"deterministic", "gaze_vlm_click"}),
    ("Go back.", {"deterministic", "gaze_vlm_click"}),
    ("Search for mechanical keyboards on Google", {"open_url"}),
    ("Click.", {"deterministic"}),
    ("Um, click here.", {"deterministic"}),
    ("Double click.", {"deterministic"}),
    ("Right click.", {"deterministic"}),
    ("Click on Settings.", {"gaze_vlm_click"}),
    ("Uh, click on Sign in please.", {"gaze_vlm_click"}),
    ("Press the Reload button.", {"gaze_vlm_click", "deterministic"}),
    ("Click on the search bar.", {"gaze_vlm_click"}),
    ("Type hello world.", {"type", "type_fallback"}),
    ("Um, type how are you doing today", {"type", "type_fallback"}),
    ("Type hello in Search", {"gaze_vlm_click", "type"}),
    ("Press enter.", {"deterministic"}),
    ("Hit escape.", {"deterministic"}),
    ("Copy that.", {"deterministic"}),
    ("Paste it.", {"deterministic"}),
    ("Undo that.", {"deterministic"}),
    ("Select all.", {"deterministic"}),
    ("Delete that line.", {"deterministic"}),
    ("Uh, press backspace.", {"deterministic"}),
    ("Scroll down.", {"deterministic", "scroll"}),
    ("Um, scroll up a little.", {"deterministic", "scroll"}),
    ("Go to the top of the page.", {"deterministic", "scroll"}),
    ("Scroll to the bottom.", {"deterministic", "scroll"}),
    ("Next window.", {"deterministic"}),
    ("Pause the video.", {"deterministic"}),
    ("Mute.", {"deterministic"}),
    ("Ask what is on my screen?", {"assistant", "assistant_unavailable"}),
    ("Hey, what is this error about?", {"assistant", "assistant_unavailable"}),
    ("Summarize this page for me.", {"assistant", "assistant_unavailable"}),
    ("Hey did you grab coffee earlier?", {"ignored"}),
    ("Yeah I think we should open that later maybe.", {"ignored"}),
    ("Type of thing I really like.", {"ignored"}),
    ("Close the sidebar on the Gemini website.", {"gaze_vlm_click"}),
]


@pytest.mark.parametrize(("utterance", "expected_routes"), EVERYDAY_CASES)
def test_everyday_user_interactions(utterance: str, expected_routes: set[str]) -> None:
    router = VoiceCommandRouter(
        DryRunPointerBackend(1440, 900),
        llm_agent=None,
        targeting=_FakeTargeting(),  # type: ignore[arg-type]
        system1=_ChatterRejectSystemOne(),
    )
    res = router.dispatch(utterance)
    assert res.route in expected_routes, f"{utterance!r} -> {res.route!r} ({res.detail!r})"


FILLER_CASES: list[str] = [
    "Uh, open YouTube.",
    "Um, open Google in a new tab.",
    "Hey, can you click on Settings?",
    "Like, scroll down please.",
    "Okay, copy that.",
    "Actually, undo.",
    "Just close this tab.",
    "Wait, go back.",
    "Er, type hello world.",
    "Please open a new tab, thanks.",
]


@pytest.mark.parametrize("utterance", FILLER_CASES)
def test_fillers_parse_deterministically(utterance: str) -> None:
    parsed = parse_command(utterance, click_grounding=True, firefox_tab_control=False)
    assert not isinstance(parsed, (Empty, Unmatched)), f"Failed deterministic parse: {utterance!r}"


def test_bare_type_with_punctuation_does_not_type_period() -> None:
    assert isinstance(parse_command("Type."), Unmatched)
    assert isinstance(parse_command("Dictate..."), Unmatched)


def test_spelled_letters_and_phonetic_tab_matching() -> None:
    from keyless.targeting.scoring import clean_query, collapse_spelled_letters, keyword_scores

    assert collapse_spelled_letters("H E T Z and E R") == "hetzner"
    assert clean_query("H E T Z and E R tab") == "hetzner"

    hetzner_tab = Candidate(
        id="ax-hetzner",
        bbox=(400, 32, 90, 41),
        role="radio button",
        text="[Hetzner] Ignition > Deployment | Coolify - Part of group Chrome form filling",
        source="ax",
        confidence=1.0,
    )
    other_tab = Candidate(
        id="ax-other",
        bbox=(800, 32, 90, 41),
        role="radio button",
        text="Cluely",
        source="ax",
        confidence=1.0,
    )
    for query in ("Hetzner", "Hatner", "H E T Z and E R"):
        scored = keyword_scores(query, [other_tab, hetzner_tab], (735.0, 478.0), action="switch_tab")
        assert scored, f"No match for {query!r}"
        assert scored[0][1].id == "ax-hetzner"
        assert scored[0][0] >= 82.0


def test_macos_shortcuts_emit_nonempty_cmd_chords(monkeypatch: pytest.MonkeyPatch) -> None:
    import sys

    class _SpyPointer(DryRunPointerBackend):
        def __init__(self) -> None:
            super().__init__(1440, 900)
            self.combos: list[tuple[str, ...]] = []

        def key_combo(self, *keys: str) -> None:
            self.combos.append(keys)

    monkeypatch.setattr(sys, "platform", "darwin")
    ptr = _SpyPointer()
    router = VoiceCommandRouter(ptr)

    for phrase, expected in [
        ("Close tab.", ("LEFTMETA", "W")),
        ("Close this tab.", ("LEFTMETA", "W")),
        ("Open a new tab.", ("LEFTMETA", "T")),
        ("Copy that.", ("LEFTMETA", "C")),
        ("Paste it.", ("LEFTMETA", "V")),
        ("Undo that.", ("LEFTMETA", "Z")),
        ("Refresh the page.", ("LEFTMETA", "R")),
        ("Go back.", ("LEFTMETA", "LEFTBRACE")),
        ("Next tab.", ("LEFTCTRL", "TAB")),
    ]:
        ptr.combos.clear()
        res = router.dispatch(phrase)
        assert res.route == "deterministic", f"{phrase!r} -> {res}"
        assert ptr.combos == [expected], f"{phrase!r} sent {ptr.combos}, expected {[expected]}"


def test_desktop_vs_web_disambiguation_and_installed_app_priority() -> None:
    class _AppAx(_FakeAx):
        def focus_window(self, q: str) -> bool:
            return q.strip().lower() in {"claude", "chatgpt", "terminal"}

    class _AppTargeting(_FakeTargeting):
        def __init__(self) -> None:
            super().__init__()
            self.desktop_atspi = _AppAx()

    router = VoiceCommandRouter(
        DryRunPointerBackend(1440, 900),
        targeting=_AppTargeting(),  # type: ignore[arg-type]
        system1=_ChatterRejectSystemOne(),
    )

    # Installed app wins on unqualified "Open Claude" and explicit "Open the Claude Desktop app"
    r_desk = router.dispatch("Open the Claude Desktop app.")
    assert r_desk.route == "os_window_switch", f"got {r_desk}"
    r_plain = router.dispatch("Open Claude.")
    assert r_plain.route == "os_window_switch", f"got {r_plain}"

    # Explicit web hints always open the website
    r_web = router.dispatch("Open Claude website.")
    assert r_web.route == "open_url" and r_web.detail == "Opened https://claude.ai"
    r_tab = router.dispatch("Open Claude in a new tab.")
    assert r_tab.route == "open_url" and r_tab.detail == "Opened https://claude.ai"

    # Web-only service (YouTube not installed as desktop app) falls back to browser URL
    r_yt = router.dispatch("Open YouTube.")
    assert r_yt.route == "open_url" and r_yt.detail == "Opened https://www.youtube.com"


def test_scroll_all_the_way_down_and_up_emits_burst_scroll() -> None:
    class _ScrollSpy(DryRunPointerBackend):
        def __init__(self) -> None:
            super().__init__(1440, 900)
            self.scrolls: list[tuple[int, int]] = []

        def scroll(self, dy: int = 0, dx: int = 0) -> None:
            self.scrolls.append((dx, dy))

    ptr = _ScrollSpy()
    router = VoiceCommandRouter(ptr)

    r_down = router.dispatch("Scroll all the way down.")
    assert r_down.route == "scroll" and "bottom" in r_down.detail
    assert len(ptr.scrolls) >= 8 and sum(dy for _, dy in ptr.scrolls) <= -600

    ptr.scrolls.clear()
    r_up = router.dispatch("Scroll all the way up.")
    assert r_up.route == "scroll" and "top" in r_up.detail
    assert len(ptr.scrolls) >= 8 and sum(dy for _, dy in ptr.scrolls) >= 600
