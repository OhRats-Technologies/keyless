"""Counterexamples to the invariants modelled in ``proofs/lean``.

Each ``xfail(strict=True)`` test reproduces a concrete trace that the Lean model
cannot prove as stated. The trace is deterministic; when a fix lands the strict
marker turns the test into a failure so the marker is removed deliberately.

The Lean obligations these mirror:

* ``Keyless.Cursor.hide_failure_dual`` / ``show_failure_none`` — the ordered
  cursor handoff is only sound if both primitives succeed.
* ``Keyless.SeqLock.phantom_frame`` — the reader accepts an even sequence
  without checking that any write ever committed.
"""

from __future__ import annotations

import uuid

import pytest

from keyless.ipc.state import FLAG_FACE_DETECTED, SharedGazeReader, SharedGazeWriter
from keyless.platform.macos import pointer_mode


class _EyeCursor:
    def __init__(self, ready: bool = True) -> None:
        self.ready = ready
        self.visible = True
        self.changes: list[bool] = []

    def set_visible(self, visible: bool) -> None:
        self.visible = bool(visible)
        self.changes.append(self.visible)


class _Harness:
    """Pointer-mode coordinator with injectable, optionally failing OS calls."""

    def __init__(
        self,
        *,
        ready: bool = True,
        hide_raises: bool = False,
        show_raises: bool = False,
        idle_switch: float = 1.0,
    ) -> None:
        self.eye = _EyeCursor(ready)
        self.x = 100.0
        self.y = 200.0
        self.pressed = False
        self.hide_raises = hide_raises
        self.show_raises = show_raises
        self.inside_hide: list[tuple[bool, bool]] = []
        self.mode = pointer_mode.MacOSPointerVisibility(
            self.eye,
            idle_switch_sec=idle_switch,
            read_button=lambda: self.pressed,
            read_position=lambda: (self.x, self.y),
            hide_cursor=self._hide,
            show_cursor=self._show,
        )
        self.mode._last_activity = 0.0

    def _hide(self) -> None:
        self.inside_hide.append((self.eye.visible, self.mode._system_visible))
        if self.hide_raises:
            raise RuntimeError("CGDisplayHideCursor failed")

    def _show(self) -> None:
        if self.show_raises:
            raise RuntimeError("CGDisplayShowCursor failed")

    @property
    def exactly_one_visible(self) -> bool:
        return self.eye.visible != self.mode._system_visible


def test_committed_pointer_transitions_keep_exactly_one_cursor() -> None:
    """The sound path: with working primitives every committed transition is legal."""
    harness = _Harness()
    for now in (10.0, 10.2, 11.0):
        harness.mode.poll_once(now)
        assert harness.exactly_one_visible, now

    harness.pressed = True
    harness.mode.poll_once(11.05)
    assert harness.exactly_one_visible

    harness.pressed = False
    harness.mode.force_eye_mode()
    assert harness.exactly_one_visible

    harness.mode.set_eye_allowed(False)
    assert harness.exactly_one_visible


@pytest.mark.xfail(
    strict=True,
    reason=(
        "Keyless.Cursor.hide_failure_dual: _hide_system_cursor swallows a failed "
        "CGDisplayHideCursor, so entering eye mode leaves the overlay and the "
        "hardware pointer visible at once"
    ),
)
def test_failed_hide_leaves_two_cursors() -> None:
    harness = _Harness(hide_raises=True)
    harness.mode.poll_once(10.0)
    assert harness.exactly_one_visible
    assert (harness.eye.visible, harness.mode._system_visible) == (True, True)


@pytest.mark.xfail(
    strict=True,
    reason=(
        "Keyless.Cursor.show_failure_none: _show_system_cursor swallows a failed "
        "CGDisplayShowCursor, so leaving eye mode hides the overlay and never "
        "brings the hardware pointer back (zero cursors)"
    ),
)
def test_failed_show_leaves_no_cursor() -> None:
    harness = _Harness(show_raises=True)
    harness.mode.poll_once(10.0)
    assert harness.eye.visible is True and harness.mode._system_visible is False

    harness.pressed = True
    harness.mode.poll_once(10.1)
    assert harness.exactly_one_visible
    assert (harness.eye.visible, harness.mode._system_visible) == (False, False)


@pytest.mark.xfail(
    strict=True,
    reason=(
        "Keyless.Cursor.showEye_transient_dual: the ordered handoff shows the "
        "overlay before hiding the pointer, so at sub-call granularity both are "
        "visible; AGENTS rule 4 reads 'exactly one' as instantaneous"
    ),
)
def test_handoff_is_transiently_two_cursors() -> None:
    harness = _Harness()
    harness.mode.poll_once(10.0)
    assert harness.exactly_one_visible
    # Recorded inside `_hide_cursor_fn`, after the overlay was shown and before
    # the hardware cursor was hidden: the strict "exactly one" view fails here.
    assert harness.inside_hide and all(
        eye != system for eye, system in harness.inside_hide
    )


def _unique_shm_name() -> str:
    return "kk_formal_" + uuid.uuid4().hex[:10]


@pytest.mark.xfail(
    strict=True,
    reason=(
        "Keyless.SeqLock.phantom_frame: a freshly zeroed segment has an even "
        "sequence, so the reader returns GazeState(0, 0, 0) although no write "
        "completed; it should be None or gated on a committed flag"
    ),
)
def test_reader_accepts_an_unwritten_frame() -> None:
    name = _unique_shm_name()
    writer = SharedGazeWriter(shm_name=name)
    try:
        reader = SharedGazeReader(shm_name=name)
        try:
            first = reader.read()
        finally:
            reader.close()
    finally:
        writer.close(unlink=True)

    assert first is None


@pytest.mark.xfail(
    strict=True,
    reason=(
        "SharedGazeWriter.__init__ zeroes the segment even when it attaches to "
        "an existing one, erasing the live publisher's committed frame; a second "
        "writer must not reset the sequence or the buffer"
    ),
)
def test_second_writer_erases_a_live_frame() -> None:
    name = _unique_shm_name()
    first = SharedGazeWriter(shm_name=name)
    try:
        first.write(1234.0, 567.0, FLAG_FACE_DETECTED, timestamp_ns=42)
        second = SharedGazeWriter(shm_name=name)
        try:
            reader = SharedGazeReader(shm_name=name)
            try:
                observed = reader.read()
            finally:
                reader.close()
        finally:
            second.close(unlink=False)
    finally:
        first.close(unlink=True)

    assert observed is not None
    assert (observed.x, observed.y, observed.seq) == (1234.0, 567.0, 2)
