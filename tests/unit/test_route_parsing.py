"""Table and property tests for pure command parsing."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from keyless.routing import commands as C
from keyless.routing.parsing import (
    normalize_command,
    parse_command,
    parse_voice_click_command,
    parse_voice_scroll_command,
)

COMMAND_TYPES = (
    C.Empty,
    C.GazeClick,
    C.Media,
    C.KeyAction,
    C.WindowCycle,
    C.WindowControl,
    C.WindowSnap,
    C.FocusApp,
    C.SwitchTab,
    C.AmbiguousSwitch,
    C.NewTab,
    C.SyncWindow,
    C.SaveIcon,
    C.Scroll,
    C.ClickIntent,
    C.TypeText,
    C.Terminal,
    C.Ask,
    C.BrowserInstruction,
    C.DictateText,
    C.Unmatched,
)


@pytest.mark.parametrize(
    ("transcript", "expected"),
    [
        ("", C.Empty),
        ("   ", C.Empty),
        ("click", C.GazeClick),
        ("Click here.", C.GazeClick),
        ("pause video", C.Media),
        ("sync window", C.SyncWindow),
        ("new tab", C.NewTab),
        ("close window", C.WindowControl),
        ("minimize", C.WindowControl),
        ("maximize window", C.WindowControl),
        ("move window left", C.WindowSnap),
        ("restore window", C.WindowSnap),
        ("next window", C.WindowCycle),
        ("last window", C.WindowCycle),
        ("focus firefox", C.FocusApp),
        ("open app terminal", C.FocusApp),
        ("tab 2", C.SwitchTab),
        ("go to tab docs", C.SwitchTab),
        ("switch to docs", C.AmbiguousSwitch),
        ("save icon as gear", C.SaveIcon),
        ("scroll down", C.Scroll),
        ("copy", C.KeyAction),
        ("click submit", C.ClickIntent),
        ("type hello", C.TypeText),
        ("terminal ls -la", C.Terminal),
        ("ask why is the sky blue", C.Ask),
        ("browser open example", C.BrowserInstruction),
        ("what's this", C.BrowserInstruction),
        ("just some words", C.Unmatched),
    ],
)
def test_parse_command_table(transcript: str, expected: type) -> None:
    assert isinstance(parse_command(transcript), expected)


def test_gaze_click_words_cover_every_binding() -> None:
    for phrase, (action, button, double) in C.GAZE_CLICK_WORDS.items():
        parsed = parse_command(phrase)
        assert parsed == C.GazeClick(action, button, double)


def test_media_bindings_cover_every_phrase() -> None:
    for phrase, (dom_action, key) in C.MEDIA_BINDINGS.items():
        assert parse_command(phrase) == C.Media(dom_action, key)


def test_key_bindings_that_are_not_shadowed_parse_to_key_actions() -> None:
    shadowed_scroll = {"scroll down", "scroll up", "page down", "page up"}
    shadowed_new_tab = {"new tab"}
    shadowed_window_cycle = {
        "next window",
        "previous window",
        "prev window",
        "last window",
    }
    for phrase, binding in C.KEY_BINDINGS.items():
        parsed = parse_command(phrase)
        if phrase in shadowed_new_tab:
            assert isinstance(parsed, C.NewTab)
        elif phrase in shadowed_window_cycle:
            assert isinstance(parsed, C.WindowCycle)
        elif phrase in shadowed_scroll:
            assert isinstance(parsed, C.Scroll)
        else:
            assert parsed == binding


@pytest.mark.parametrize(
    ("transcript", "action", "target"),
    [
        ("click Send", "click", "send"),
        ("Press the Submit button", "click", "submit button"),
        ("double click Play", "double_click", "play"),
        ("right click the icon", "right_click", "icon"),
        ("hover over Settings", "hover", "settings"),
        ("click the Save and type report", "type_into", "save"),
        ("type quarterly plan in the search box", "type_into", "search box"),
        ("click", None, None),
        ("type hello", None, None),
    ],
)
def test_click_parser_table(
    transcript: str, action: str | None, target: str | None
) -> None:
    intent = parse_voice_click_command(transcript)
    if action is None:
        assert intent is None
        return
    assert intent is not None
    assert intent.action == action
    assert intent.target_query == target


@pytest.mark.parametrize(
    ("transcript", "tokens"),
    [
        ("scroll down", ("down", "normal", "", -6)),
        ("scroll up a little", ("up", "small", "", 3)),
        ("scroll left a lot", ("left", "large", "", 11)),
        ("scroll right", ("right", "normal", "", -6)),
        ("page down", ("down", "large", "", -11)),
        ("page up", ("up", "large", "", 11)),
        ("scroll to top", ("top", "large", "", 25)),
        ("scroll to bottom", ("bottom", "large", "", -25)),
        ("start scrolling", ("down", "normal", "start", 0)),
        ("stop scrolling", ("down", "normal", "stop", 0)),
        ("scroll faster", ("down", "normal", "faster", 0)),
        ("not a scroll", None),
    ],
)
def test_scroll_parser_table(transcript: str, tokens: tuple | None) -> None:
    parsed = parse_voice_scroll_command(transcript)
    if tokens is None:
        assert parsed is None
        return
    assert parsed is not None
    direction, amount, continuous, ticks = tokens
    assert (
        parsed.direction,
        parsed.amount,
        parsed.continuous,
        parsed.wheel_ticks,
    ) == (direction, amount, continuous, ticks)


def test_click_grounding_decides_whether_type_into_wins() -> None:
    with_grounding = parse_command("type hello in the search box", click_grounding=True)
    without_grounding = parse_command(
        "type hello in the search box", click_grounding=False
    )
    assert with_grounding == C.ClickIntent("type_into", "search box", "hello")
    assert without_grounding == C.TypeText("hello in the search box")


def test_firefox_tab_control_decides_whether_new_tab_query_routes() -> None:
    assert parse_command("new tab docs", firefox_tab_control=True) == C.NewTab("docs")
    assert parse_command("new tab docs", firefox_tab_control=False) == C.Unmatched()


@given(st.text(max_size=120))
def test_parse_is_total_and_deterministic(text: str) -> None:
    first = parse_command(text)
    assert isinstance(first, COMMAND_TYPES)
    assert parse_command(text) == first


@given(
    st.sampled_from(["down", "up", "left", "right"]),
    st.sampled_from(["", " a little", " a lot", " slightly", " far"]),
)
def test_directional_scroll_sign_and_magnitude(direction: str, modifier: str) -> None:
    parsed = parse_voice_scroll_command(f"scroll {direction}{modifier}")
    assert parsed is not None
    magnitude = abs(parsed.wheel_ticks)
    expected = 3 if modifier.strip() in ("a little", "slightly") else (
        11 if modifier.strip() in ("a lot", "far") else 6
    )
    assert magnitude == expected
    if direction in ("down", "right"):
        assert parsed.wheel_ticks < 0
    else:
        assert parsed.wheel_ticks > 0


@given(st.text(max_size=120))
def test_normalize_is_idempotent(text: str) -> None:
    once = normalize_command(text)
    assert normalize_command(once) == once


@given(st.text(max_size=120))
def test_whitespace_only_is_empty(text: str) -> None:
    if not text.strip():
        assert isinstance(parse_command(text), C.Empty)
