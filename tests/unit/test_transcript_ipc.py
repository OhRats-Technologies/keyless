"""Transcript file shared with the screen overlay."""

from __future__ import annotations

from keyless.ipc.transcript import read_transcript, write_transcript


def test_write_transcript_is_atomic_and_increments_sequence(tmp_path) -> None:
    path = tmp_path / "transcript.json"
    assert read_transcript(path) is None
    first = write_transcript(path, "  click   send  ")
    assert first is not None and first.text == "click send" and first.seq == 1
    second = write_transcript(path, "scroll down")
    assert second is not None and second.seq == 2
    loaded = read_transcript(path)
    assert loaded is not None
    assert loaded.text == "scroll down"
    assert loaded.seq == 2
    assert loaded.source == "parakeet"
    assert loaded.meta == {}


def test_write_transcript_roundtrips_silent_meta(tmp_path) -> None:
    path = tmp_path / "transcript.json"
    meta = {
        "mode": "act",
        "primary": "Click 'Send'",
        "alternatives": ["Click 'Attach'"],
        "target": {"x": 420, "y": 310, "w": 84, "h": 34},
    }
    written = write_transcript(path, "Proposed: Click 'Send'", source="silent_blink", meta=meta)
    assert written is not None
    assert written.meta == meta
    loaded = read_transcript(path)
    assert loaded is not None
    assert loaded.source == "silent_blink"
    assert loaded.meta["primary"] == "Click 'Send'"
    assert loaded.meta["target"]["x"] == 420


def test_write_transcript_ignores_empty_text(tmp_path) -> None:
    assert write_transcript(tmp_path / "transcript.json", "   ") is None
