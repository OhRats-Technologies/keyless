"""Regression tests for counterexamples found by the Lean models in ``proofs/lean``.

Cursor handoff (``Keyless.Cursor.hide_failure_dual`` / ``show_failure_none``):
the rollback fixes are pinned in ``test_pointer_mode.py``
(``test_hide_failure_rolls_back_so_the_pointer_stays_alone`` and
``test_show_failure_rolls_back_so_the_eye_stays_alone``).

Shared-memory seqlock (``Keyless.SeqLock.phantom_frame`` and the attach reset)
is pinned here.
"""

from __future__ import annotations

import uuid

from keyless.gaze.channel import FLAG_FACE_DETECTED, SharedGazeReader, SharedGazeWriter


def _unique_shm_name() -> str:
    return "kk_formal_" + uuid.uuid4().hex[:10]


def test_reader_sees_no_frame_before_the_first_commit() -> None:
    name = _unique_shm_name()
    writer = SharedGazeWriter(shm_name=name)
    try:
        reader = SharedGazeReader(shm_name=name)
        try:
            assert reader.read() is None
            writer.write(1.0, 2.0, FLAG_FACE_DETECTED, timestamp_ns=7)
            frame = reader.read()
        finally:
            reader.close()
    finally:
        writer.close(unlink=True)

    assert frame is not None
    assert (frame.x, frame.y, frame.seq) == (1.0, 2.0, 2)


def test_restarted_writer_keeps_the_last_frame() -> None:
    name = _unique_shm_name()
    original = SharedGazeWriter(shm_name=name)
    original.write(1234.0, 567.0, FLAG_FACE_DETECTED, timestamp_ns=42)
    original.close(unlink=False)

    restarted = SharedGazeWriter(shm_name=name)
    try:
        reader = SharedGazeReader(shm_name=name)
        try:
            observed = reader.read()
            restarted.write(1.0, 1.0, 0, timestamp_ns=43)
            after = reader.read()
        finally:
            reader.close()
    finally:
        restarted.close(unlink=True)

    assert observed is not None
    assert (observed.x, observed.y, observed.seq) == (1234.0, 567.0, 2)
    assert after is not None and after.seq == 4
