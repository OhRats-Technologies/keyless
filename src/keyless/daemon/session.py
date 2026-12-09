"""Daemon composition root: build components, start them, stop them.

``DaemonSession`` is pure wiring. The branching that remains (attach to a gaze
publisher or fall back to voice-only, choose the eye-cursor sink) is expressed as
construction order and one explicit phase machine from
:mod:`keyless.core.lifecycle`. Tests inject :class:`DaemonFactories` so the
voice-only path runs with no camera, mic, display or model.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Protocol

from rich.console import Console

from keyless.config import AppConfig
from keyless.core.lifecycle import DaemonEvent, DaemonLifecycle, DaemonPhase
from keyless.daemon.components import (
    Recording,
    default_layout,
    make_firefox_bridge,
    make_gaze_sink,
    make_gaze_source,
    make_pointer,
    make_pointer_mode,
    make_recording,
    prune_retired_models,
)
from keyless.daemon.gaze_hub import GazeHub
from keyless.daemon.silent import SilentRuntime, build_silent_runtime
from keyless.daemon.voice import VoiceRuntime, build_voice_runtime
from keyless.gaze import GazeSource, run_gaze_loop
from keyless.platform.base import DisplayLayout, PointerBackend

logger = logging.getLogger(__name__)

__all__ = ["DaemonFactories", "DaemonSession", "run_combined_daemon"]


class _Stoppable(Protocol):
    def start(self) -> None: ...

    def stop(self) -> None: ...


class _Bridge(_Stoppable, Protocol):
    @property
    def bound_port(self) -> int: ...

    def start(self) -> bool: ...


@dataclass
class DaemonFactories:
    """Every side-effecting component builder, replaceable in tests."""

    prune_models: Callable[[], None] = prune_retired_models
    layout: Callable[[], DisplayLayout] = default_layout
    gaze_source: Callable[[], GazeSource] = make_gaze_source
    pointer: Callable[..., PointerBackend] = make_pointer
    gaze_sink: Callable[..., tuple[PointerBackend, object | None, bool]] = make_gaze_sink
    pointer_mode: Callable[[object | None], _Stoppable | None] = make_pointer_mode
    firefox_bridge: Callable[[AppConfig], _Bridge | None] = make_firefox_bridge
    recording: Callable[..., Recording | None] = make_recording
    voice: Callable[..., VoiceRuntime] = build_voice_runtime
    silent: Callable[..., SilentRuntime] = build_silent_runtime
    gaze_loop: Callable[..., None] = run_gaze_loop
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep


class DaemonSession:
    def __init__(
        self,
        config: AppConfig,
        *,
        console: Console,
        factories: DaemonFactories | None = None,
        enable_vision: bool = True,
        enable_audio: bool = True,
        dictate_unprefixed: bool = False,
        dry_run: bool = False,
        silent_mode: bool | None = None,
    ) -> None:
        self.config = config
        self.console = console
        self.factories = factories or DaemonFactories()
        self.silent_mode = bool(config.silent_blink_mode if silent_mode is None else silent_mode)
        self.requested_vision = enable_vision
        self.enable_audio = enable_audio and not self.silent_mode
        self.dictate_unprefixed = dictate_unprefixed
        self.dry_run = dry_run
        self.lifecycle = DaemonLifecycle()
        self.vision_enabled = False
        self._gaze_source: GazeSource | None = None
        self._pointer: PointerBackend | None = None
        self._gaze_move = False
        self._pointer_mode: _Stoppable | None = None
        self._hub: GazeHub | None = None
        self._bridge: _Bridge | None = None
        self._recording: Recording | None = None
        self._voice: VoiceRuntime | None = None
        self._silent: SilentRuntime | None = None
        self._stoppers: list[Callable[[], None]] = []

    @property
    def phase(self) -> DaemonPhase:
        return self.lifecycle.phase

    # -- build -------------------------------------------------------------

    def build(self) -> DaemonPhase:
        """Construct every component; no component is started here."""
        self.lifecycle.apply(DaemonEvent.BUILD)
        self.factories.prune_models()
        layout = self.factories.layout()

        vision = self.requested_vision
        source: GazeSource | None = None
        if vision:
            try:
                source = self.factories.gaze_source()
            except FileNotFoundError:
                self.console.print(
                    "[yellow]No gaze model is publishing frames yet; "
                    "running voice-only until one starts.[/yellow]"
                )
                vision = False
        self.vision_enabled = vision
        self._gaze_source = source

        pointer = self.factories.pointer(self.config, layout, self.dry_run)
        overlay: object | None = None
        move = False
        if vision:
            pointer, overlay, move = self.factories.gaze_sink(
                self.config, pointer, self.dry_run
            )
        self._pointer = pointer
        self._gaze_move = bool(move)
        self._pointer_mode = self.factories.pointer_mode(overlay)

        hub = GazeHub(layout)
        self._hub = hub
        if self.config.firefox_bridge_enabled:
            self._bridge = self.factories.firefox_bridge(self.config)
        hub.attach_bridge(self._bridge)

        self._recording = self.factories.recording(
            self.config, self._bridge, hub.gaze, self.console
        )
        if self.silent_mode:
            self._silent = self.factories.silent(
                self.config,
                console=self.console,
                hub=hub,
                pointer=pointer,
                layout=layout,
                bridge=self._bridge,
                enable_vision=vision,
            )
        elif self.enable_audio:
            self._voice = self.factories.voice(
                self.config,
                console=self.console,
                hub=hub,
                pointer=pointer,
                layout=layout,
                bridge=self._bridge,
                recording=self._recording.recorder if self._recording is not None else None,
                enable_vision=vision,
                dictate_unprefixed=self.dictate_unprefixed,
            )
        return self.lifecycle.phase

    # -- start / run / stop ------------------------------------------------

    def _register(self, stop: Callable[[], None]) -> None:
        self._stoppers.append(stop)

    def start(self) -> bool:
        """Start built components. Returns False when startup must abort."""
        self.lifecycle.apply(DaemonEvent.START)
        if self._bridge is not None:
            self._register(self._bridge.stop)
            if self._bridge.start():
                self.console.print(
                    "[green]Browser bridge listening on "
                    f"ws://127.0.0.1:{self._bridge.bound_port}[/green]"
                )
            else:
                self.console.print(
                    f"[yellow]Browser bridge port {self._bridge.port} is busy; "
                    "another Keyless process owns it.[/yellow]"
                )
        if self._pointer_mode is not None:
            self._register(self._pointer_mode.stop)
            self._pointer_mode.start()
        if self._recording is not None:
            self._register(self._recording.stop)
            self._recording.start()
        if self._silent is not None:
            self._register(self._silent.stop)
            if not self._silent.start():
                return False
        if self._voice is not None:
            self._register(self._voice.stop)
            if not self._voice.start():
                return False
        return True

    def run(
        self,
        *,
        duration_sec: float | None = None,
        stop_event: threading.Event | None = None,
    ) -> None:
        if self.lifecycle.phase is not DaemonPhase.RUNNING:
            raise RuntimeError(f"cannot run in phase {self.lifecycle.phase.value!r}")
        if self.vision_enabled:
            self.console.print(self._gaze_mode_line())
            hub = self._hub
            self.factories.gaze_loop(
                self._gaze_source,
                self._pointer,
                on_frame=hub.on_frame if hub is not None else None,
                stop_event=stop_event,
                duration_sec=duration_sec,
                move_enabled=self._gaze_move,
            )
            return
        self._idle(duration_sec, stop_event)

    def _gaze_mode_line(self) -> str:
        pointer = self._pointer
        if getattr(pointer, "is_agent_cursor_sink", False):
            mode = "eye cursor on cua-driver's independent overlay"
        elif self.config.gaze_cursor_control and not self._gaze_move:
            mode = "internal gaze guide (agent cursor unavailable; mouse untouched)"
        elif self.config.gaze_cursor_control:
            mode = "eye-mouse cursor control"
        else:
            mode = "internal gaze guide (physical mouse untouched)"
        return (
            f"Attached to gaze frames ({mode}, dry_run={self.dry_run}). "
            "Press Ctrl+C to stop."
        )

    def _idle(self, duration_sec: float | None, stop_event: threading.Event | None) -> None:
        started = self.factories.clock()
        while stop_event is None or not stop_event.is_set():
            if duration_sec is not None and self.factories.clock() - started >= duration_sec:
                break
            self.factories.sleep(0.1)

    def stop(self) -> None:
        if self.lifecycle.phase is DaemonPhase.STOPPED:
            return
        for stop in reversed(self._stoppers):
            try:
                stop()
            except Exception as exc:  # one failing teardown must not leak the rest
                logger.warning("daemon component teardown failed: %s", exc)
        self._stoppers.clear()
        for component in (self._gaze_source, self._pointer):
            close = getattr(component, "close", None)
            if callable(close):
                close()
        self.lifecycle.apply(DaemonEvent.STOP)


def run_combined_daemon(
    config: AppConfig,
    enable_vision: bool = True,
    enable_audio: bool = True,
    dictate_unprefixed: bool = False,
    dry_run: bool = False,
    duration_sec: float | None = None,
    console: Console | None = None,
    *,
    silent_mode: bool | None = None,
    factories: DaemonFactories | None = None,
) -> None:
    """Run the gaze-overlay/voice daemon around the model-agnostic seam.

    ``enable_vision`` means "attach to the gaze frame channel published by a
    model process". If no publisher exists, the daemon runs voice-only instead
    of failing; it never calibrates and never moves the real pointer implicitly.
    """
    out = console or Console()
    effective_silent = bool(config.silent_blink_mode if silent_mode is None else silent_mode)
    if not enable_vision and not enable_audio and not effective_silent:
        raise ValueError("At least one of vision or audio must be enabled.")
    session = DaemonSession(
        config,
        console=out,
        factories=factories,
        enable_vision=enable_vision,
        enable_audio=enable_audio,
        dictate_unprefixed=dictate_unprefixed,
        dry_run=dry_run,
        silent_mode=effective_silent,
    )
    try:
        session.build()
        if session.start():
            session.run(duration_sec=duration_sec)
    except KeyboardInterrupt:
        out.print("\nStopped.")
    finally:
        session.stop()
