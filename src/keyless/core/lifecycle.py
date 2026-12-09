"""App lifecycle as explicit state machines.

Two machines live here:

* :class:`SessionState` -- what the UI shows for the daemon it controls
  (stopped / listening / paused / error). :class:`NullController` and
  :class:`DaemonController` drive it through :data:`SESSION_TRANSITIONS`.
* :class:`DaemonPhase` -- the in-process daemon's own build/start/stop phase.
  :class:`keyless.daemon.session.DaemonSession` drives it through
  :data:`DAEMON_TRANSITIONS`.

Transitions are data. Every (state, event) pair is exercised in
``tests/unit/test_lifecycle.py``; a pair missing from the table raises
:class:`IllegalTransition`.
"""

from __future__ import annotations

import signal
import subprocess
import sys
import threading
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Protocol

from keyless.config.paths import AppPaths, current_paths
from keyless.core.failures import DaemonFailureReport, inspect_daemon_error

__all__ = [
    "DAEMON_TRANSITIONS",
    "SESSION_TRANSITIONS",
    "DaemonController",
    "DaemonFailureReport",
    "DaemonPhase",
    "IllegalTransition",
    "NullController",
    "SessionController",
    "SessionEvent",
    "SessionMachine",
    "SessionState",
    "SessionStatus",
    "inspect_daemon_error",
    "next_daemon_phase",
    "next_session_state",
]


class IllegalTransition(RuntimeError):
    """An event was offered to a state that does not accept it."""

    def __init__(self, state: Enum, event: Enum) -> None:
        super().__init__(f"{type(state).__name__} {state.value!r} does not accept {event.value!r}")
        self.state = state
        self.event = event


# ---------------------------------------------------------------------------
# UI session state
# ---------------------------------------------------------------------------


class SessionState(str, Enum):
    STOPPED = "stopped"
    LISTENING = "listening"
    PAUSED = "paused"
    ERROR = "error"


class SessionEvent(str, Enum):
    START = "start"
    PAUSE = "pause"
    QUIT = "quit"
    FAILED = "failed"


SESSION_TRANSITIONS: dict[tuple[SessionState, SessionEvent], SessionState] = {
    (SessionState.STOPPED, SessionEvent.START): SessionState.LISTENING,
    (SessionState.LISTENING, SessionEvent.START): SessionState.LISTENING,
    (SessionState.PAUSED, SessionEvent.START): SessionState.LISTENING,
    (SessionState.ERROR, SessionEvent.START): SessionState.LISTENING,
    (SessionState.STOPPED, SessionEvent.PAUSE): SessionState.PAUSED,
    (SessionState.LISTENING, SessionEvent.PAUSE): SessionState.PAUSED,
    (SessionState.PAUSED, SessionEvent.PAUSE): SessionState.PAUSED,
    (SessionState.STOPPED, SessionEvent.QUIT): SessionState.STOPPED,
    (SessionState.LISTENING, SessionEvent.QUIT): SessionState.STOPPED,
    (SessionState.PAUSED, SessionEvent.QUIT): SessionState.STOPPED,
    (SessionState.ERROR, SessionEvent.QUIT): SessionState.STOPPED,
    (SessionState.STOPPED, SessionEvent.FAILED): SessionState.ERROR,
    (SessionState.LISTENING, SessionEvent.FAILED): SessionState.ERROR,
    (SessionState.PAUSED, SessionEvent.FAILED): SessionState.ERROR,
    (SessionState.ERROR, SessionEvent.FAILED): SessionState.ERROR,
}


def next_session_state(state: SessionState, event: SessionEvent) -> SessionState:
    try:
        return SESSION_TRANSITIONS[(state, event)]
    except KeyError:
        raise IllegalTransition(state, event) from None


@dataclass(frozen=True)
class SessionStatus:
    state: SessionState = SessionState.STOPPED
    detail: str = ""


class SessionMachine:
    """Hold one :class:`SessionStatus` and apply checked transitions."""

    def __init__(self, status: SessionStatus | None = None) -> None:
        self._status = status or SessionStatus()

    @property
    def status(self) -> SessionStatus:
        return self._status

    def apply(self, event: SessionEvent, *, detail: str = "") -> SessionStatus:
        state = next_session_state(self._status.state, event)
        self._status = SessionStatus(state, detail)
        return self._status


class SessionController(Protocol):
    @property
    def status(self) -> SessionStatus: ...

    def start(self) -> SessionStatus: ...

    def pause(self) -> SessionStatus: ...

    def quit(self) -> None: ...


class NullController:
    """Used by tests and screenshots; records requested transitions."""

    def __init__(self) -> None:
        self._machine = SessionMachine()
        self.history: list[str] = []

    @property
    def status(self) -> SessionStatus:
        return self._machine.status

    def start(self) -> SessionStatus:
        self.history.append("start")
        return self._machine.apply(SessionEvent.START, detail="Dry run; no daemon process.")

    def pause(self) -> SessionStatus:
        self.history.append("pause")
        try:
            return self._machine.apply(SessionEvent.PAUSE, detail="Paused.")
        except IllegalTransition:
            return self._machine.status

    def quit(self) -> None:
        self.history.append("quit")
        try:
            self._machine.apply(SessionEvent.QUIT, detail="Stopped.")
        except IllegalTransition:
            pass


# ---------------------------------------------------------------------------
# In-process daemon phase
# ---------------------------------------------------------------------------


class DaemonPhase(str, Enum):
    NEW = "new"
    BUILT = "built"
    RUNNING = "running"
    STOPPED = "stopped"


class DaemonEvent(str, Enum):
    BUILD = "build"
    START = "start"
    STOP = "stop"


DAEMON_TRANSITIONS: dict[tuple[DaemonPhase, DaemonEvent], DaemonPhase] = {
    (DaemonPhase.NEW, DaemonEvent.BUILD): DaemonPhase.BUILT,
    (DaemonPhase.STOPPED, DaemonEvent.BUILD): DaemonPhase.BUILT,
    (DaemonPhase.BUILT, DaemonEvent.START): DaemonPhase.RUNNING,
    (DaemonPhase.NEW, DaemonEvent.STOP): DaemonPhase.STOPPED,
    (DaemonPhase.BUILT, DaemonEvent.STOP): DaemonPhase.STOPPED,
    (DaemonPhase.RUNNING, DaemonEvent.STOP): DaemonPhase.STOPPED,
    (DaemonPhase.STOPPED, DaemonEvent.STOP): DaemonPhase.STOPPED,
}


def next_daemon_phase(phase: DaemonPhase, event: DaemonEvent) -> DaemonPhase:
    try:
        return DAEMON_TRANSITIONS[(phase, event)]
    except KeyError:
        raise IllegalTransition(phase, event) from None


class DaemonLifecycle:
    def __init__(self) -> None:
        self._phase = DaemonPhase.NEW

    @property
    def phase(self) -> DaemonPhase:
        return self._phase

    def apply(self, event: DaemonEvent) -> DaemonPhase:
        self._phase = next_daemon_phase(self._phase, event)
        return self._phase


# ---------------------------------------------------------------------------
# Subprocess-backed controller
# ---------------------------------------------------------------------------


class DaemonController:
    """Spawn ``python -m keyless.main run`` as a child process.

    Pause stops the child (the daemon has no pause IPC yet) and resume starts it
    again.  This keeps the engine untouched and the CLI as the fallback.
    """

    def __init__(
        self,
        *,
        paths: AppPaths | None = None,
        extra_args: list[str] | None = None,
        python: str | None = None,
    ) -> None:
        self.paths = paths or current_paths()
        self.extra_args = list(extra_args or ["run"])
        self.python = python or sys.executable
        self._proc: subprocess.Popen[bytes] | None = None
        self._log: object | None = None
        self._machine = SessionMachine()
        self._last_failure: DaemonFailureReport | None = None
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._reaping: list[tuple[subprocess.Popen[bytes], threading.Thread]] = []

    @property
    def failure_report(self) -> DaemonFailureReport | None:
        return self._last_failure

    @property
    def status(self) -> SessionStatus:
        with self._lock:
            if self._proc is not None and self._proc.poll() is not None:
                code = int(self._proc.returncode or 1)
                self._proc = None
                self._close_log()
                report = inspect_daemon_error(self.paths.logs_dir / "daemon.log", code)
                self._last_failure = report
                self._machine.apply(
                    SessionEvent.FAILED, detail=f"{report.summary}. {report.hint}"
                )
            return self._machine.status

    def start(self) -> SessionStatus:
        with self._cond:
            self._drain_reapers_locked(timeout=2.5)
            if self._proc is not None and self._proc.poll() is None:
                return self._machine.apply(SessionEvent.START, detail="Already running.")
            self.paths.ensure_directories()
            log_path = self.paths.logs_dir / "daemon.log"
            args = list(self.extra_args)
            try:
                from keyless.config.schema import AppConfig

                cfg = AppConfig.load(self.paths.settings_path)
                if cfg.camera_backend == "pipewire" and "--camera-backend" not in args:
                    args.extend(["--camera-backend", "pipewire"])
                if cfg.silent_blink_mode and "--silent" not in args and "--no-silent" not in args:
                    args.append("--silent")
            except Exception:
                pass
            try:
                log = log_path.open("ab")
                self._log = log
                self._proc = subprocess.Popen(
                    [self.python, "-m", "keyless.main", *args],
                    cwd=str(Path(__file__).resolve().parents[3]),
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                )
            except OSError as exc:
                self._close_log()
                return self._machine.apply(
                    SessionEvent.FAILED, detail=f"Could not start: {exc}"
                )
            return self._machine.apply(SessionEvent.START, detail="Listening.")

    def pause(self) -> SessionStatus:
        """Report paused immediately and stop the child in the background.

        The daemon does not unwind on SIGINT while its vision loop is inside a
        camera call, so waiting for it here would stall the control plane for
        seconds. The reaper escalates to SIGTERM and then SIGKILL; `start`
        drains all active reapers under the condition lock before spawning so a
        quick resume cannot race the old process.
        """
        with self._cond:
            proc = self._proc
            self._proc = None
            self._close_log()
            try:
                status = self._machine.apply(SessionEvent.PAUSE, detail="Paused.")
            except IllegalTransition:
                return self._machine.status
            if proc is None or proc.poll() is not None:
                return status
            try:
                proc.send_signal(signal.SIGINT)
            except OSError:
                pass
            reaper = threading.Thread(
                target=self._reap, args=(proc,), name="keyless-daemon-reap", daemon=True
            )
            self._reaping.append((proc, reaper))
            reaper.start()
            return status

    def _drain_reapers_locked(self, timeout: float = 2.5) -> None:
        """Wait until every background reaper finishes; force-kill stragglers.

        Must be called with ``self._cond`` held. Re-checks ``self._reaping``
        after every wakeup so a concurrent ``pause()`` cannot slip a new child
        past ``start()``.
        """
        while self._reaping:
            self._cond.wait(timeout=timeout)
            if not self._reaping:
                break
            for proc, _thread in list(self._reaping):
                if proc.poll() is None:
                    try:
                        proc.kill()
                    except OSError:
                        pass
            self._cond.wait(timeout=1.0)

    def _reap(self, proc: subprocess.Popen[bytes]) -> None:
        try:
            try:
                proc.wait(timeout=0.3)
            except subprocess.TimeoutExpired:
                try:
                    proc.terminate()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=1.5)
                except subprocess.TimeoutExpired:
                    try:
                        proc.kill()
                    except OSError:
                        pass
                    proc.wait()
        finally:
            current = threading.current_thread()
            with self._cond:
                self._reaping = [
                    entry for entry in self._reaping if entry[1] is not current
                ]
                self._cond.notify_all()

    def _close_log(self) -> None:
        if self._log is not None:
            try:
                self._log.close()  # type: ignore[attr-defined]
            except Exception:
                pass
            self._log = None

    def quit(self) -> None:
        with self._cond:
            self.pause()
            self._drain_reapers_locked(timeout=3.0)
            if self._machine.status.state is not SessionState.STOPPED:
                self._machine.apply(SessionEvent.QUIT, detail="Stopped.")
