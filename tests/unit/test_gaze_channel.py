"""Shared-memory gaze layout: frozen offsets plus an encode/decode property."""

from __future__ import annotations

from hypothesis import given, strategies as st

from keyless.gaze.channel import (
    FLAG_FACE_DETECTED,
    GAZE_STATE_LAYOUT,
    LAYOUT_VERSION,
    SHM_NAME,
    SHM_SIZE,
    SharedGazeReader,
    SharedGazeWriter,
)


def test_layout_is_one_frozen_spec() -> None:
    assert SHM_NAME == "keyless_gaze_v1"
    assert LAYOUT_VERSION == 1
    assert GAZE_STATE_LAYOUT.name == SHM_NAME
    assert GAZE_STATE_LAYOUT.version == LAYOUT_VERSION
    assert GAZE_STATE_LAYOUT.struct.format == "=QddIIQ"
    assert GAZE_STATE_LAYOUT.offsets == {
        "seq": 0,
        "x": 8,
        "y": 16,
        "flags": 24,
        "reserved": 28,
        "timestamp_ns": 32,
    }
    assert GAZE_STATE_LAYOUT.size == SHM_SIZE == 40


@given(
    x=st.floats(allow_nan=False, allow_infinity=False),
    y=st.floats(allow_nan=False, allow_infinity=False),
    flags=st.integers(0, 2**32 - 1),
    timestamp_ns=st.integers(0, 2**64 - 1),
    seq=st.integers(0, 2**64 - 1),
)
def test_encode_decode_round_trip(
    x: float, y: float, flags: int, timestamp_ns: int, seq: int
) -> None:
    values = {
        "seq": seq,
        "x": x,
        "y": y,
        "flags": flags,
        "reserved": 0,
        "timestamp_ns": timestamp_ns,
    }
    encoded = GAZE_STATE_LAYOUT.pack(values)
    assert len(encoded) == SHM_SIZE
    assert GAZE_STATE_LAYOUT.unpack(encoded) == values


def test_writer_reader_round_trip() -> None:
    writer = SharedGazeWriter(shm_name="kk_test_state_roundtrip")
    try:
        writer.write(2450.5, 810.25, FLAG_FACE_DETECTED, timestamp_ns=123)
        reader = SharedGazeReader(shm_name=writer.shm_name)
        try:
            state = reader.read()
        finally:
            reader.close()
    finally:
        writer.close(unlink=True)
    assert state is not None
    assert (state.x, state.y, state.flags) == (2450.5, 810.25, FLAG_FACE_DETECTED)
    assert state.timestamp_ns == 123
    assert state.seq % 2 == 0
