"""Lifecycle state machines: every (state, event) pair, plus the controllers."""

from __future__ import annotations

import itertools

import pytest

from keyless.core.lifecycle import (
    DAEMON_TRANSITIONS,
    SESSION_TRANSITIONS,
    DaemonEvent,
    DaemonLifecycle,
    DaemonPhase,
    IllegalTransition,
    NullController,
    SessionEvent,
    SessionMachine,
    SessionState,
    SessionStatus,
    next_daemon_phase,
    next_session_state,
)


def test_session_transition_table_is_exhaustive_and_deterministic() -> None:
    for state, event in itertools.product(SessionState, SessionEvent):
        expected = SESSION_TRANSITIONS.get((state, event))
        if expected is None:
            with pytest.raises(IllegalTransition):
                next_session_state(state, event)
        else:
            assert next_session_state(state, event) is expected


def test_only_pausing_a_crashed_session_is_illegal() -> None:
    illegal = [
        (state, event)
        for state, event in itertools.product(SessionState, SessionEvent)
        if (state, event) not in SESSION_TRANSITIONS
    ]
    assert illegal == [(SessionState.ERROR, SessionEvent.PAUSE)]


@pytest.mark.parametrize("state", list(SessionState))
def test_start_from_any_state_listens(state: SessionState) -> None:
    assert next_session_state(state, SessionEvent.START) is SessionState.LISTENING


@pytest.mark.parametrize("state", list(SessionState))
def test_quit_from_any_state_stops(state: SessionState) -> None:
    assert next_session_state(state, SessionEvent.QUIT) is SessionState.STOPPED


@pytest.mark.parametrize("state", list(SessionState))
def test_failure_from_any_state_is_error(state: SessionState) -> None:
    assert next_session_state(state, SessionEvent.FAILED) is SessionState.ERROR


def test_session_machine_records_detail_and_is_frozen() -> None:
    machine = SessionMachine()
    assert machine.status == SessionStatus(SessionState.STOPPED, "")
    status = machine.apply(SessionEvent.START, detail="Listening.")
    assert status == SessionStatus(SessionState.LISTENING, "Listening.")
    with pytest.raises(Exception):
        status.state = SessionState.ERROR  # type: ignore[misc]


def test_null_controller_drives_the_same_machine() -> None:
    controller = NullController()
    assert controller.status.state is SessionState.STOPPED
    assert controller.start().state is SessionState.LISTENING
    assert controller.pause().state is SessionState.PAUSED
    controller.quit()
    assert controller.status.state is SessionState.STOPPED
    assert controller.history == ["start", "pause", "quit"]


def test_null_controller_pause_is_a_no_op_after_failure() -> None:
    machine = SessionMachine()
    machine.apply(SessionEvent.FAILED, detail="boom")
    with pytest.raises(IllegalTransition):
        machine.apply(SessionEvent.PAUSE)
    assert machine.status.detail == "boom"


def test_daemon_phase_table_is_exhaustive() -> None:
    for phase, event in itertools.product(DaemonPhase, DaemonEvent):
        expected = DAEMON_TRANSITIONS.get((phase, event))
        if expected is None:
            with pytest.raises(IllegalTransition):
                next_daemon_phase(phase, event)
        else:
            assert next_daemon_phase(phase, event) is expected


def test_daemon_cannot_start_before_build() -> None:
    lifecycle = DaemonLifecycle()
    with pytest.raises(IllegalTransition):
        lifecycle.apply(DaemonEvent.START)
    lifecycle.apply(DaemonEvent.BUILD)
    lifecycle.apply(DaemonEvent.START)
    assert lifecycle.phase is DaemonPhase.RUNNING
    lifecycle.apply(DaemonEvent.STOP)
    assert lifecycle.phase is DaemonPhase.STOPPED


def test_build_again_after_stop() -> None:
    lifecycle = DaemonLifecycle()
    for event in (DaemonEvent.BUILD, DaemonEvent.START, DaemonEvent.STOP):
        lifecycle.apply(event)
    assert lifecycle.apply(DaemonEvent.BUILD) is DaemonPhase.BUILT
