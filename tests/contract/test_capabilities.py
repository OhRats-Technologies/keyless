"""Contract tests for capability probes and the shared report."""

from __future__ import annotations

from pathlib import Path

from keyless.platform.base import CapabilityStatus, PermissionState
from keyless.platform.capabilities import Capability, detect_capabilities
from keyless.platform.probes import (
    probe_audio,
    probe_cameras,
    probe_hotkeys,
    probe_pointer,
    probe_screen,
)


class _FakeSoundDevice:
    def __init__(self, devices: list[dict[str, object]]) -> None:
        self._devices = devices

    def query_devices(self) -> list[dict[str, object]]:
        return self._devices


class _BrokenSoundDevice:
    def query_devices(self) -> list[dict[str, object]]:
        raise RuntimeError("PortAudio unavailable")


def test_pointer_probe_reports_missing_device(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setattr(
        "keyless.platform.linux.portal_pointer.portal_remote_desktop_available",
        lambda: False,
    )
    info = probe_pointer(tmp_path / "missing-uinput")
    assert info.status is CapabilityStatus.NEEDS_PERMISSION
    assert info.permission is PermissionState.DENIED
    assert "missing" in info.detail


def test_pointer_probe_reports_write_access(tmp_path: Path) -> None:
    device = tmp_path / "uinput"
    device.touch()
    assert probe_pointer(device).status is CapabilityStatus.AVAILABLE


def test_audio_probe_handles_devices_empty_and_errors() -> None:
    ok = probe_audio(_FakeSoundDevice([{"name": "Mic", "max_input_channels": 1}]))
    assert ok.status is CapabilityStatus.AVAILABLE

    empty = probe_audio(_FakeSoundDevice([{"name": "Out", "max_input_channels": 0}]))
    assert empty.status is CapabilityStatus.NEEDS_PERMISSION
    assert empty.permission is PermissionState.DENIED

    broken = probe_audio(_BrokenSoundDevice())
    assert broken.status is CapabilityStatus.UNAVAILABLE


def test_cameras_and_hotkeys_probes_on_empty_roots(tmp_path: Path) -> None:
    assert probe_cameras(tmp_path / "no-v4l").status is CapabilityStatus.UNAVAILABLE
    assert probe_hotkeys(tmp_path / "no-input").status in {
        CapabilityStatus.UNAVAILABLE,
        CapabilityStatus.NEEDS_PERMISSION,
    }


def test_screen_probe_checks_session_and_gdbus() -> None:
    wayland = probe_screen(
        env={"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0"},
        has_gdbus=True,
    )
    assert wayland.status is CapabilityStatus.AVAILABLE
    assert "wayland" in wayland.detail

    missing = probe_screen(env={}, has_gdbus=False)
    assert missing.status is CapabilityStatus.UNAVAILABLE
    assert "gdbus" in missing.detail


def test_detect_capabilities_returns_every_capability_row() -> None:
    report = detect_capabilities(
        platform_name="linux",
        env={"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "wayland-0"},
        sounddevice_module=_FakeSoundDevice([{"name": "Mic", "max_input_channels": 1}]),
    )
    assert report.platform == "linux"
    for cap in (Capability.POINTER, Capability.AUDIO, Capability.CAMERAS, Capability.SCREEN_CAPTURE):
        assert report.get(cap) is not None
