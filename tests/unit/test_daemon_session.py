"""Daemon wiring: deterministic voice-only startup, safety, and teardown.

Every external component is a fake here: no display, camera, microphone, model
or subprocess is touched, and no sleep happens because the loop duration is 0.
"""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pytest
from rich.console import Console

from keyless.config.schema import AppConfig
from keyless.core.lifecycle import DaemonPhase
from keyless.daemon import DaemonFactories, DaemonSession, run_combined_daemon
from keyless.daemon.gaze_hub import GazeHub
from keyless.daemon.voice import CaptionsGate
from keyless.gaze import GazeFrame
from keyless.gaze.channel import FLAG_FACE_DETECTED
from keyless.platform.base import DisplayLayout, MonitorInfo


def _layout() -> DisplayLayout:
    monitor = MonitorInfo(
        connector="main",
        x=0,
        y=0,
        width=1920,
        height=1080,
        physical_width=1920,
        physical_height=1080,
        scale=1.0,
        is_primary=True,
    )
    return DisplayLayout(monitors=(monitor,), total_width=1920, total_height=1080)


LAYOUT = _layout()


def _config(**overrides: object) -> AppConfig:
    values = dict(
        firefox_bridge_enabled=False,
        gaze_collect_enabled=False,
        tts_enabled=False,
        gaze_vlm_enabled=False,
        gaze_cursor_control=False,
    )
    values.update(overrides)
    return AppConfig(**values)


class FakePointer:
    def __init__(self) -> None:
        self.closed = False
        self.clicks: list[int] = []

    def close(self) -> None:
        self.closed = True

    def click(self, button: int = 1) -> None:
        self.clicks.append(button)


class FakeSource:
    def __init__(self) -> None:
        self.closed = False

    def read(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True


class FakeVoice:
    def __init__(self, ok: bool = True) -> None:
        self.ok = ok
        self.started = False
        self.stopped = 0

    def start(self) -> bool:
        self.started = True
        return self.ok

    def stop(self) -> None:
        self.stopped += 1


class FakeBridge:
    def __init__(self) -> None:
        self.started = False
        self.stopped = 0
        self.is_connected = False
        self.bound_port = 8765
        self.port = 8765
        self.frames: list[tuple[float, float, int, int, int, int]] = []

    def start(self) -> bool:
        self.started = True
        return True

    def stop(self) -> None:
        self.stopped += 1

    def broadcast_gaze(self, x, y, *, mon_x, mon_y, mon_w, mon_h) -> None:
        self.frames.append((x, y, mon_x, mon_y, mon_w, mon_h))


class _Recorder:
    def __init__(self) -> None:
        self.recorder = FakeRecorder()
        self.stopped = 0

    def start(self) -> None:
        pass

    def stop(self) -> None:
        self.stopped += 1


class FakeRecorder:
    def record_voice(self, *_args, **_kwargs) -> None:
        pass


def _console() -> Console:
    return Console(file=io.StringIO(), no_color=True, width=200)


def _factories(**overrides: object) -> DaemonFactories:
    values: dict[str, object] = dict(
        prune_models=lambda: None,
        layout=lambda: LAYOUT,
        pointer=lambda config, layout, dry_run: FakePointer(),
        gaze_sink=lambda config, pointer, dry_run: (pointer, None, False),
        pointer_mode=lambda overlay: None,
        firefox_bridge=lambda config: None,
        recording=lambda *args: None,
        clock=lambda: 0.0,
        sleep=lambda seconds: None,
    )
    values.update(overrides)
    return DaemonFactories(**values)  # type: ignore[arg-type]


def _no_publisher():
    raise FileNotFoundError("no gaze writer")


def test_starts_voice_only_without_a_gaze_publisher() -> None:
    voice = FakeVoice()
    source_calls: list[int] = []
    loop_calls: list[dict[str, object]] = []

    def no_publisher():
        source_calls.append(1)
        raise FileNotFoundError("no gaze writer")

    def loop(*args, **kwargs):
        loop_calls.append({"args": args, **kwargs})

    session = DaemonSession(
        _config(),
        console=_console(),
        factories=_factories(
            gaze_source=no_publisher,
            voice=lambda *args, **kwargs: voice,
            gaze_loop=loop,
        ),
    )
    assert session.build() is DaemonPhase.BUILT
    assert session.vision_enabled is False
    assert source_calls == [1]

    assert session.start() is True
    session.run(duration_sec=0)
    assert loop_calls == []
    assert voice.started is True

    session.stop()
    assert session.phase is DaemonPhase.STOPPED
    assert voice.stopped == 1


def test_entry_point_prints_voice_only_notice() -> None:
    voice = FakeVoice()
    out = _console()
    run_combined_daemon(
        _config(),
        duration_sec=0,
        console=out,
        factories=_factories(
            gaze_source=_no_publisher,
            voice=lambda *args, **kwargs: voice,
        ),
    )
    assert "running voice-only" in out.file.getvalue()  # type: ignore[union-attr]
    assert voice.started and voice.stopped == 1


@pytest.mark.parametrize(
    ("sink_returns_overlay", "expected_move"),
    ((False, False), (True, True)),
)
def test_gaze_loop_only_moves_when_the_sink_owns_an_overlay(
    sink_returns_overlay: bool, expected_move: bool
) -> None:
    source = FakeSource()
    calls: dict[str, object] = {}
    overlay = object() if sink_returns_overlay else None

    def loop(src, pointer, **kwargs):
        calls.update(kwargs, src=src, pointer=pointer)

    session = DaemonSession(
        _config(),
        console=_console(),
        enable_audio=False,
        factories=_factories(
            gaze_source=lambda: source,
            gaze_sink=lambda config, pointer, dry_run: (pointer, overlay, sink_returns_overlay),
            gaze_loop=loop,
        ),
    )
    session.build()
    assert session.vision_enabled is True
    session.start()
    session.run(duration_sec=0, stop_event=None)

    assert calls["move_enabled"] is expected_move
    assert callable(calls["on_frame"])
    assert calls["duration_sec"] == 0
    session.stop()
    assert source.closed is True


def test_failed_voice_start_aborts_and_still_tears_down() -> None:
    voice = FakeVoice(ok=False)
    pointer = FakePointer()
    session = DaemonSession(
        _config(),
        console=_console(),
        enable_vision=False,
        factories=_factories(
            gaze_source=_no_publisher,
            pointer=lambda *args: pointer,
            voice=lambda *args, **kwargs: voice,
        ),
    )
    session.build()
    assert session.start() is False
    session.stop()
    assert voice.stopped == 1
    assert pointer.closed is True


def test_run_requires_start() -> None:
    session = DaemonSession(_config(), console=_console(), factories=_factories())
    session.build()
    with pytest.raises(RuntimeError):
        session.run(duration_sec=0)


def test_stop_is_idempotent() -> None:
    voice = FakeVoice()
    session = DaemonSession(
        _config(),
        console=_console(),
        factories=_factories(voice=lambda *args, **kwargs: voice),
    )
    session.build()
    session.start()
    session.stop()
    session.stop()
    assert voice.stopped == 1


def test_bridge_and_recording_receive_start_and_stop() -> None:
    bridge = FakeBridge()
    recording = _Recorder()
    session = DaemonSession(
        _config(firefox_bridge_enabled=True, gaze_collect_enabled=True),
        console=_console(),
        enable_audio=False,
        factories=_factories(
            gaze_source=_no_publisher,  # vision downgrades, bridge still starts
            firefox_bridge=lambda config: bridge,
            recording=lambda *args: recording,
        ),
    )
    session.build()
    assert session.start() is True
    assert bridge.started is True
    session.stop()
    assert bridge.stopped == 1
    assert recording.stopped == 1


def test_both_modes_disabled_is_rejected_before_wiring() -> None:
    with pytest.raises(ValueError):
        run_combined_daemon(_config(), enable_vision=False, enable_audio=False, console=_console())


# ---------------------------------------------------------------------------
# Gaze hub
# ---------------------------------------------------------------------------


def test_gaze_hub_tracks_latest_frame_and_broadcasts_on_the_right_monitor() -> None:
    bridge = FakeBridge()
    bridge.is_connected = True
    hub = GazeHub(LAYOUT)
    hub.attach_bridge(bridge)

    feature = np.zeros(3, dtype=np.float32)
    hub.on_frame(GazeFrame(x=10.0, y=20.0, flags=FLAG_FACE_DETECTED, feat=feature))

    assert hub.gaze() == (10.0, 20.0)
    assert hub.is_user_attending() is True
    state = hub.vlm_state()
    assert state is not None and state[2] is feature
    assert bridge.frames == [(10.0, 20.0, 0, 0, 1920, 1080)]


def test_gaze_hub_skips_broadcast_when_bridge_is_offline() -> None:
    bridge = FakeBridge()
    hub = GazeHub(LAYOUT)
    hub.attach_bridge(bridge)
    hub.on_frame(GazeFrame(x=1.0, y=2.0))
    assert bridge.frames == []
    assert hub.is_user_attending() is False


def test_gaze_hub_falls_back_to_primary_centre() -> None:
    hub = GazeHub(LAYOUT)
    assert hub.current_xy() == (960.0, 540.0)
    hub.on_frame(GazeFrame(x=100.0, y=200.0))
    assert hub.current_xy() == (100.0, 200.0)


# ---------------------------------------------------------------------------
# Captions gate
# ---------------------------------------------------------------------------


def test_captions_gate_caches_within_ttl_and_refreshes_after() -> None:
    now = [10.0]
    calls: list[Path] = []

    def load(path: Path) -> bool:
        calls.append(path)
        return True

    gate = CaptionsGate(
        Path("settings.json"), ttl_s=2.0, clock=lambda: now[0], load=load
    )
    assert gate() is True
    assert gate() is True
    assert len(calls) == 1
    now[0] += 2.0
    assert gate() is True
    assert len(calls) == 2


def test_captions_gate_disables_captions_when_the_setting_cannot_be_read() -> None:
    def load(path: Path) -> bool:
        raise OSError("unreadable")

    gate = CaptionsGate(Path("settings.json"), load=load)
    assert gate() is False
