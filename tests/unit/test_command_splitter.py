"""Table and property tests for compound voice-command splitting."""

from __future__ import annotations

import pytest
from hypothesis import given
from hypothesis import strategies as st

from keyless.routing.command_splitter import (
    execute_compound_voice_commands,
    split_trailing_voice_command,
)

_SYNTHESIZED_TAILS = {"press enter", "click submit"}


@pytest.mark.parametrize(
    ("transcript", "segments"),
    [
        ("", []),
        ("   ", []),
        ("type hello world", ["type hello world"]),
        (
            "type rust vs zig into search bar and press enter",
            ["type rust vs zig into search bar", "press enter"],
        ),
        ("type hello world click submit", ["type hello world", "click submit"]),
        (
            "click search bar and type mechanical keyboards and press enter",
            ["click search bar and type mechanical keyboards", "press enter"],
        ),
        ("type x and submit", ["type x", "click submit"]),
        ("type x, then submit", ["type x", "click submit"]),
        ("type x and click Go", ["type x", "click Go"]),
        ("hello then press return", ["hello", "press enter"]),
        ("write a poem and hit enter", ["write a poem", "press enter"]),
        ("submit", ["submit"]),
    ],
)
def test_split_table(transcript: str, segments: list[str]) -> None:
    assert split_trailing_voice_command(transcript) == segments


@given(st.text(max_size=160))
def test_split_segments_are_clean_slices_or_known_tails(text: str) -> None:
    segments = split_trailing_voice_command(text)
    if not text.strip():
        assert segments == []
        return
    assert 1 <= len(segments) <= 3
    for segment in segments:
        assert segment
        assert segment == segment.strip()
        assert segment in _SYNTHESIZED_TAILS or segment.lower() in text.lower()
    if len(segments) == 1:
        assert segments[0] == text.strip()


@given(st.text(max_size=160))
def test_split_is_deterministic(text: str) -> None:
    assert split_trailing_voice_command(text) == split_trailing_voice_command(text)


def test_execute_compound_dispatches_every_segment_with_injected_sleep() -> None:
    paused: list[float] = []
    seen: list[str] = []

    def dispatch(segment: str) -> str:
        seen.append(segment)
        return segment.upper()

    segments, results = execute_compound_voice_commands(
        "type hello and press enter",
        dispatch,
        pause_between_s=0.25,
        sleep=paused.append,
    )

    assert segments == ["type hello", "press enter"]
    assert results == ["TYPE HELLO", "PRESS ENTER"]
    assert seen == segments
    assert paused == [0.25]


def test_execute_compound_empty_transcript_does_not_dispatch() -> None:
    calls: list[str] = []
    segments, results = execute_compound_voice_commands(
        "   ", calls.append, sleep=lambda _s: None
    )
    assert (segments, results, calls) == ([], [], [])
