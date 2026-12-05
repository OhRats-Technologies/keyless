"""Cursor ownership: exactly one cursor, and the real pointer never moves.

The ownership handoff is an explicit state machine (``CursorState`` x
``CursorEvent``). These tests pin the transition table exhaustively, drive a
deterministic random simulation against fakes, and reproduce the failure cases
that used to leave two cursors on screen.
"""

from __future__ import annotations

import math

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from keyless.platform.macos import pointer_mode
from keyless.platform.macos.pointer_mode import (
    CursorEvent,
    CursorInvariantError,
    CursorState,
    MacOSPointerVisibility,
    next_state,
)


class _EyeCursor:
    def __init__(self, ready: bool = True) -> None:
        self.ready = ready
        self.visible = False
        self.changes: list[bool] = []
        self.calls = 0
        self.fail_calls: set[int] = set()

    def set_visible(self, visible: bool) -> None:
        self.calls += 1
        if self.calls in self.fail_calls:
            raise RuntimeError("overlay failure")
        self.visible = bool(visible)
        self.changes.append(self.visible)


class _FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


class _FakePointer:
    """The real pointer. Only the test's ``move`` (the user) changes its position."""

    def __init__(self) -> None:
        self.hidden = False
        self.x = 100.0
        self.y = 200.0
        self.hide_calls = 0
        self.show_calls = 0
        self.user_moves = 0
        self.fail_hide = False
        self.fail_show = False

    @property
    def visible(self) -> bool:
        return not self.hidden

    def hide(self) -> None:
        if self.fail_hide:
            raise RuntimeError("CGDisplayHideCursor failed")
        self.hide_calls += 1
        self.hidden = True

    def show(self) -> None:
        if self.fail_show:
            raise RuntimeError("CGDisplayShowCursor failed")
        self.show_calls += 1
        self.hidden = False

    def move(self, x: float, y: float) -> None:
        self.user_moves += 1
        self.x, self.y = x, y


class _Rig:
    def __init__(self, *, ready: bool = True, idle_switch: float = 1.0) -> None:
        self.clock = _FakeClock()
        self.eye = _EyeCursor(ready)
        self.pointer = _FakePointer()
        self.pressed = False
        self.mode = MacOSPointerVisibility(
            self.eye,
            idle_switch_sec=idle_switch,
            move_threshold_px=2.0,
            clock=self.clock,
            read_button=lambda: self.pressed,
            read_position=lambda: (self.pointer.x, self.pointer.y),
            hide_cursor=self.pointer.hide,
            show_cursor=self.pointer.show,
        )
        self.mode._last_activity = 0.0

    def poll(self, dt: float = 0.0) -> None:
        self.clock.advance(dt)
        self.mode.poll_once(self.clock.now)

    def click(self) -> None:
        self.pressed = True
        try:
            self.mode.poll_once(self.clock.now)
        finally:
            self.pressed = False

    def user_move(self, dx: float, dy: float) -> None:
        self.pointer.move(self.pointer.x + dx, self.pointer.y + dy)
        self.mode.poll_once(self.clock.now)


def _assert_invariants(rig: _Rig) -> None:
    state = rig.mode.state
    # The coordinator never moves the real pointer: only the test's user_move does.
    assert rig.pointer.x == rig._expected_x and rig.pointer.y == rig._expected_y
    if not state.settled:
        return
    # Exactly one cursor is visible, and the derived visibility matches the devices.
    assert state.system_cursor_visible != state.eye_visible
    assert state.system_cursor_visible == rig.pointer.visible
    assert state.eye_visible == rig.eye.visible


def _new_rig(**kwargs) -> _Rig:
    rig = _Rig(**kwargs)
    rig._expected_x, rig._expected_y = rig.pointer.x, rig.pointer.y
    return rig


# -- transition table, exhaustive -------------------------------------------------


@given(
    state=st.sampled_from(list(CursorState)),
    event=st.sampled_from(list(CursorEvent)),
    eye_ready=st.booleans(),
    idle_elapsed=st.booleans(),
)
def test_every_state_event_pair_is_total_and_safe(
    state: CursorState, event: CursorEvent, eye_ready: bool, idle_elapsed: bool
) -> None:
    result = next_state(state, event, eye_ready=eye_ready, idle_elapsed=idle_elapsed)
    assert isinstance(result, CursorState)
    # The eye overlay is only ever selected when it is available.
    if result is CursorState.EYE_OVERLAY:
        assert eye_ready
    # A degraded state always reconciles to the hardware pointer.
    if state is CursorState.DEGRADED:
        assert result is CursorState.HARDWARE_VISIBLE
    # Motion, clicks and disallowal hand back the pointer.
    if event in (
        CursorEvent.STOP,
        CursorEvent.USER_CLICK,
        CursorEvent.USER_MOVE,
        CursorEvent.DISALLOW_EYE,
    ):
        assert result is CursorState.HARDWARE_VISIBLE
    # ALLOW_EYE only grants availability; it never switches the owner, except
    # that an eye that is no longer ready hands back.
    if event is CursorEvent.ALLOW_EYE:
        if not (state is CursorState.EYE_OVERLAY and not eye_ready):
            assert result is state or state is CursorState.DEGRADED


@pytest.mark.parametrize("state", list(CursorState))
@pytest.mark.parametrize("event", list(CursorEvent))
def test_transition_table_has_no_gaps(state: CursorState, event: CursorEvent) -> None:
    for eye_ready in (False, True):
        for idle_elapsed in (False, True):
            assert isinstance(
                next_state(state, event, eye_ready=eye_ready, idle_elapsed=idle_elapsed),
                CursorState,
            )


def test_poll_is_the_only_idle_driven_handoff() -> None:
    assert (
        next_state(
            CursorState.HARDWARE_VISIBLE,
            CursorEvent.POLL,
            eye_ready=True,
            idle_elapsed=True,
        )
        is CursorState.EYE_OVERLAY
    )
    assert (
        next_state(
            CursorState.HARDWARE_VISIBLE,
            CursorEvent.POLL,
            eye_ready=True,
            idle_elapsed=False,
        )
        is CursorState.HARDWARE_VISIBLE
    )
    assert (
        next_state(
            CursorState.HARDWARE_VISIBLE,
            CursorEvent.POLL,
            eye_ready=False,
            idle_elapsed=True,
        )
        is CursorState.HARDWARE_VISIBLE
    )


# -- behavior examples ------------------------------------------------------------


def test_idle_rest_shows_the_eye_and_does_not_repeat_calls() -> None:
    rig = _new_rig()
    rig.poll(10.0)
    assert rig.mode.state is CursorState.EYE_OVERLAY
    assert (rig.pointer.hide_calls, rig.pointer.show_calls) == (1, 0)
    rig.poll(0.2)
    assert rig.mode.state is CursorState.EYE_OVERLAY
    assert (rig.pointer.hide_calls, rig.pointer.show_calls) == (1, 0)


def test_a_click_hands_off_to_exactly_one_system_cursor() -> None:
    rig = _new_rig()
    rig.poll(20.0)
    assert rig.mode.state is CursorState.EYE_OVERLAY

    rig.click()
    assert rig.mode.state is CursorState.HARDWARE_VISIBLE
    assert (rig.pointer.hide_calls, rig.pointer.show_calls) == (1, 1)
    _assert_invariants(rig)

    for dt in (0.03, 0.07, 0.15):
        rig.poll(dt)
    assert rig.pointer.show_calls == 1
    assert rig.mode.state is CursorState.HARDWARE_VISIBLE


def test_mouse_movement_switches_back_and_idle_restores_the_eye() -> None:
    rig = _new_rig()
    rig.poll(30.0)
    assert rig.mode.state is CursorState.EYE_OVERLAY

    rig.user_move(8.0, 0.0)
    rig._expected_x, rig._expected_y = rig.pointer.x, rig.pointer.y
    assert rig.mode.state is CursorState.HARDWARE_VISIBLE
    assert rig.pointer.show_calls == 1

    rig.poll(0.8)
    assert rig.mode.state is CursorState.HARDWARE_VISIBLE
    rig.poll(0.35)
    assert rig.mode.state is CursorState.EYE_OVERLAY
    assert rig.pointer.hide_calls == 2


def test_eye_waits_for_the_overlay_before_hiding_the_pointer() -> None:
    rig = _new_rig(ready=False)
    rig.poll(40.0)
    assert rig.eye.changes == []
    assert rig.mode.state is CursorState.HARDWARE_VISIBLE

    rig.eye.ready = True
    rig.poll(0.05)
    assert rig.mode.state is CursorState.EYE_OVERLAY
    assert rig.eye.changes == [True]
    assert rig.pointer.hide_calls == 1


def test_start_begins_in_eye_mode_and_stop_restores_the_pointer() -> None:
    rig = _new_rig()
    rig.mode.start()
    try:
        assert rig.mode.state is CursorState.EYE_OVERLAY
        assert rig.pointer.hide_calls == 1
    finally:
        rig.mode.stop()
    assert rig.mode.state is CursorState.HARDWARE_VISIBLE
    assert rig.pointer.show_calls == 1


def test_seeded_pointer_position_does_not_count_as_movement() -> None:
    rig = _new_rig()
    rig.mode._last_x, rig.mode._last_y = rig.pointer.x, rig.pointer.y
    rig.poll(60.0)
    assert rig.mode.state is CursorState.EYE_OVERLAY
    assert rig.pointer.show_calls == 0


def test_start_with_eye_unavailable_hides_an_already_drawn_overlay() -> None:
    # AgentCursorOverlay is created enabled and seeded on screen; a start while
    # the eye is disallowed must not leave two cursors visible.
    rig = _new_rig(ready=False)
    rig.eye.visible = True
    rig.mode.start()
    try:
        assert rig.mode.state is CursorState.HARDWARE_VISIBLE
        assert rig.eye.visible is False
        assert rig.pointer.visible is True
    finally:
        rig.mode.stop()


def test_disallowing_the_eye_hands_back_and_blocks_idle_return() -> None:
    rig = _new_rig()
    rig.poll(30.0)
    assert rig.mode.state is CursorState.EYE_OVERLAY

    rig.mode.set_eye_allowed(False)
    assert rig.mode.state is CursorState.HARDWARE_VISIBLE
    assert (rig.pointer.hide_calls, rig.pointer.show_calls) == (1, 1)
    for dt in (1.0, 4.0, 25.0):
        rig.poll(dt)
    assert rig.mode.state is CursorState.HARDWARE_VISIBLE
    assert rig.pointer.show_calls == 1

    rig.mode.set_eye_allowed(True)
    rig.poll(1.0)
    assert rig.mode.state is CursorState.EYE_OVERLAY
    assert (rig.pointer.hide_calls, rig.pointer.show_calls) == (2, 1)


# -- failure cases (the old coordinator left two cursors here) --------------------


def test_hide_failure_rolls_back_so_the_pointer_stays_alone() -> None:
    rig = _new_rig()
    rig.pointer.fail_hide = True
    rig.poll(10.0)
    # Old behavior: _eye_visible=True and _system_visible=True -> two cursors.
    assert rig.mode.state is CursorState.HARDWARE_VISIBLE
    assert rig.eye.visible is False
    assert rig.pointer.visible is True
    _assert_invariants(rig)


def test_show_failure_rolls_back_so_the_eye_stays_alone() -> None:
    rig = _new_rig()
    rig.poll(10.0)
    assert rig.mode.state is CursorState.EYE_OVERLAY

    rig.pointer.fail_show = True
    rig.click()
    assert rig.mode.state is CursorState.EYE_OVERLAY
    assert rig.eye.visible is True
    assert rig.pointer.visible is False
    _assert_invariants(rig)


def test_unrecoverable_effect_enters_degraded_and_recovers_on_next_poll() -> None:
    rig = _new_rig()
    rig.pointer.fail_hide = True
    rig.eye.fail_calls = {2}  # the rollback of the overlay fails too
    rig.poll(10.0)
    assert rig.mode.state is CursorState.DEGRADED

    rig.pointer.fail_hide = False
    rig.eye.fail_calls = set()
    rig.poll(0.1)
    assert rig.mode.state is CursorState.HARDWARE_VISIBLE
    assert rig.pointer.visible is True
    assert rig.eye.visible is False
    _assert_invariants(rig)


def test_showing_the_eye_while_unavailable_raises(monkeypatch) -> None:
    rig = _new_rig(ready=False)
    monkeypatch.setattr(
        pointer_mode, "next_state", lambda *args, **kwargs: CursorState.EYE_OVERLAY
    )
    with pytest.raises(CursorInvariantError):
        rig.poll(10.0)


# -- deterministic simulation -----------------------------------------------------

_step = st.one_of(
    st.tuples(st.just("poll"), st.floats(0.0, 2.0, allow_nan=False, allow_infinity=False)),
    st.tuples(st.just("click")),
    st.tuples(
        st.just("move"),
        st.floats(-40.0, 40.0, allow_nan=False, allow_infinity=False),
        st.floats(-40.0, 40.0, allow_nan=False, allow_infinity=False),
    ),
    st.tuples(st.just("allow")),
    st.tuples(st.just("disallow")),
    st.tuples(st.just("overlay"), st.booleans()),
)


def _apply(rig: _Rig, step: tuple) -> None:
    kind = step[0]
    if kind == "poll":
        rig.poll(step[1])
    elif kind == "click":
        rig.click()
    elif kind == "move":
        rig.user_move(step[1], step[2])
        rig._expected_x, rig._expected_y = rig.pointer.x, rig.pointer.y
    elif kind == "allow":
        rig.mode.set_eye_allowed(True)
    elif kind == "disallow":
        rig.mode.set_eye_allowed(False)
    elif kind == "overlay":
        rig.eye.ready = step[1]
        # The overlay cannot be trusted while it reports not-ready: simulate it
        # vanishing and let this same step's poll reconcile the handoff.
        if not rig.eye.ready:
            rig.eye.visible = False
        rig.mode.poll_once(rig.clock.now)
    else:  # pragma: no cover - strategy is closed
        raise AssertionError(kind)


@given(steps=st.lists(_step, max_size=60))
@settings(max_examples=300, deadline=None)
def test_random_event_sequences_keep_exactly_one_cursor(steps: list[tuple]) -> None:
    rig = _new_rig()
    for step in steps:
        _apply(rig, step)
        _assert_invariants(rig)
        if rig.mode.state is not CursorState.DEGRADED:
            assert rig.pointer.x == rig._expected_x
            assert math.isfinite(rig.pointer.x)
