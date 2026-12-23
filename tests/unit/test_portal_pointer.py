"""Unit tests for rootless Linux XDG RemoteDesktop portal pointer detection and routing."""

from __future__ import annotations

from pathlib import Path

from keyless.platform.base import CapabilityStatus
from keyless.platform.probes import probe_pointer


def test_probe_pointer_uses_portal_without_uinput_permissions(monkeypatch, tmp_path: Path) -> None:
    missing = tmp_path / "no-uinput"
    monkeypatch.setattr(
        "keyless.platform.linux.portal_pointer.portal_remote_desktop_available",
        lambda: True,
    )
    info = probe_pointer(device=missing)
    assert info.status is CapabilityStatus.AVAILABLE
    assert "RemoteDesktop portal" in info.detail


def test_probe_pointer_fails_only_when_both_uinput_and_portal_unavailable(
    monkeypatch, tmp_path: Path
) -> None:
    missing = tmp_path / "no-uinput"
    monkeypatch.setattr(
        "keyless.platform.linux.portal_pointer.portal_remote_desktop_available",
        lambda: False,
    )
    info = probe_pointer(device=missing)
    assert info.status is CapabilityStatus.NEEDS_PERMISSION
