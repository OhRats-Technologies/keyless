"""Lifecycle state machines: every (state, event) pair, plus the controllers."""

from __future__ import annotations

import itertools
from pathlib import Path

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


def test_daemon_controller_never_spawns_two_children_concurrently(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import subprocess
    import threading
    import time

    from keyless.config.paths import AppPaths
    from keyless.core.lifecycle import DaemonController

    active_lock = threading.Lock()
    active_count = 0
    max_active = 0
    spawned = 0

    class FakeProc:
        def __init__(self) -> None:
            nonlocal active_count, max_active, spawned
            self._exited = threading.Event()
            self.returncode: int | None = None
            with active_lock:
                spawned += 1
                active_count += 1
                max_active = max(max_active, active_count)

        def poll(self) -> int | None:
            return self.returncode

        def send_signal(self, _sig: int) -> None:
            # Simulate a child that takes a moment to exit after SIGINT.
            def _finish() -> None:
                time.sleep(0.05)
                self._die(0)

            threading.Thread(target=_finish, daemon=True).start()

        def terminate(self) -> None:
            self._die(-15)

        def kill(self) -> None:
            self._die(-9)

        def _die(self, code: int) -> None:
            nonlocal active_count
            if not self._exited.is_set():
                self.returncode = code
                self._exited.set()
                with active_lock:
                    active_count -= 1

        def wait(self, timeout: float | None = None) -> int:
            if not self._exited.wait(timeout=timeout):
                raise subprocess.TimeoutExpired(cmd="fake", timeout=timeout or 0.0)
            return int(self.returncode or 0)

    monkeypatch.setattr(subprocess, "Popen", lambda *a, **kw: FakeProc())
    paths = AppPaths(
        config_dir=tmp_path / "config",
        data_dir=tmp_path / "data",
        cache_dir=tmp_path / "cache",
        logs_dir=tmp_path / "logs",
    )
    controller = DaemonController(paths=paths)

    barrier = threading.Barrier(6)

    def _storm(idx: int) -> None:
        barrier.wait()
        for _ in range(4):
            if idx % 2 == 0:
                controller.start()
            else:
                controller.pause()

    threads = [threading.Thread(target=_storm, args=(i,)) for i in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5.0)
    controller.quit()

    assert spawned >= 1
    assert max_active == 1
    assert active_count == 0
