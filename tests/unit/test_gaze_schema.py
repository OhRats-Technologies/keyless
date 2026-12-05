"""Schema v0: typed section round-trip and versioning invariants."""

from __future__ import annotations

import json

import pytest
from hypothesis import given, settings, strategies as st

from keyless.gaze.event_types import (
    Event,
    FrameSection,
    HeadPose,
    InteractionSection,
    PredictionSection,
    ScreenCandidate,
    ScreenSection,
    parse_event,
)
from keyless.gaze.schema import (
    SCHEMA_VERSION,
    SUPPORTED_SCHEMA_VERSIONS,
    SchemaViolation,
    check_schema_version,
    make_event,
    validate_event,
)

_finite = st.floats(
    min_value=-1e6, max_value=1e6, allow_nan=False, allow_infinity=False, width=32
)
_non_negative = st.floats(
    min_value=0.0, max_value=1e6, allow_nan=False, allow_infinity=False, width=32
)
_probability = st.floats(min_value=0.0, max_value=1.0, allow_nan=False, allow_infinity=False)
_text = st.text(alphabet=st.characters(min_codepoint=32, max_codepoint=126), max_size=12)
_name = st.text(alphabet=st.characters(min_codepoint=32, max_codepoint=126), min_size=1, max_size=8)
_point = st.tuples(_finite, _finite)

_candidates = st.builds(
    ScreenCandidate,
    id=_name,
    bbox=st.tuples(_finite, _finite, _non_negative, _non_negative),
    role=st.none() | _text,
    text=st.none() | _text,
    visual=st.none() | _name,
    score=st.none() | _probability,
    source=st.none() | st.sampled_from(["ax", "dom", "ocr", "visual"]),
)

_frames = st.builds(
    FrameSection,
    cams=st.lists(_name, max_size=2).map(tuple),
    head_pose=st.none() | st.builds(HeadPose, yaw=_finite, pitch=_finite, roll=_finite),
    features=st.lists(_finite, min_size=1, max_size=3).map(tuple),
    landmarks=st.lists(st.lists(_finite, min_size=2, max_size=2), max_size=2).map(tuple),
)

_screens = st.builds(
    ScreenSection,
    display_id=st.none() | st.integers(min_value=0, max_value=8),
    app=st.none() | _name,
    window_id=st.none() | st.integers(min_value=0, max_value=10_000),
    screenshot=st.none() | _name,
    candidates=st.lists(_candidates, max_size=3).map(tuple),
)

_predictions = st.builds(
    PredictionSection,
    top=st.none() | _name,
    p=st.none() | _probability,
    entropy=_non_negative,
    pixel=st.none() | _point,
)

_interactions = st.builds(
    InteractionSection,
    kind=st.sampled_from(["click", "voice", "correction", "hover"]),
    mouse=st.none() | _point,
    target=st.none() | _name,
    voice=st.none() | _text,
    accepted=st.none() | st.booleans(),
    latency_ms=st.none() | _non_negative,
)


@st.composite
def _events(draw: st.DrawFn) -> Event:
    tags = draw(
        st.lists(
            st.sampled_from(["frame", "screen", "prediction", "interaction"]),
            min_size=1,
            max_size=4,
            unique=True,
        )
    )
    built = {
        "frame": draw(_frames),
        "screen": draw(_screens),
        "prediction": draw(_predictions),
        "interaction": draw(_interactions),
    }
    return Event(
        session_id=draw(_name),
        ts_ns=draw(st.integers(min_value=0, max_value=2**62)),
        **{tag: built[tag] if tag in tags else None for tag in built},
    )


@given(_events())
@settings(max_examples=200, deadline=None)
def test_typed_event_round_trips_through_the_wire_format(event: Event) -> None:
    mapping = event.to_dict()

    assert validate_event(mapping) == []
    assert parse_event(mapping) == event
    assert json.loads(json.dumps(mapping)) == mapping


@given(_events())
@settings(max_examples=100, deadline=None)
def test_serialize_parse_is_idempotent(event: Event) -> None:
    once = parse_event(event.to_dict()).to_dict()
    twice = parse_event(once).to_dict()

    assert once == twice


@given(_events())
@settings(max_examples=100, deadline=None)
def test_section_tags_discriminate_the_serialized_sections(event: Event) -> None:
    tags = set(event.section_tags)

    assert tags == set(event.to_dict()) - {"session_id", "ts_ns"}
    for tag in tags:
        assert event.section(tag) is getattr(event, tag)


def test_unknown_keys_survive_typed_round_trip() -> None:
    raw = make_event(
        "s",
        1,
        screen={
            "display_id": 0,
            "future": {"x": 1},
            "candidates": [{"id": "a", "bbox": [0, 0, 1, 1], "future": "y"}],
        },
    )
    written = parse_event(raw).to_dict()

    assert written["screen"]["future"] == {"x": 1}
    assert written["screen"]["candidates"][0]["future"] == "y"


def test_parse_reports_every_violation() -> None:
    with pytest.raises(SchemaViolation) as raised:
        parse_event({"session_id": "", "ts_ns": -1})

    message = str(raised.value)
    assert "session_id" in message
    assert "ts_ns" in message
    assert "section" in message


def test_supported_version_is_read() -> None:
    assert SCHEMA_VERSION == 0
    assert SUPPORTED_SCHEMA_VERSIONS == {0}
    assert check_schema_version(0) == 0


@pytest.mark.parametrize("version", [1, -1, "0", None, True, 0.0])
def test_unsupported_version_is_rejected(version: object) -> None:
    with pytest.raises(SchemaViolation, match="schema_version"):
        check_schema_version(version)
