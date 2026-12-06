"""Packaging structure and cross-platform capability-report tests."""

from __future__ import annotations

import configparser
from pathlib import Path

from keyless.platform.base import CapabilityStatus
from keyless.platform.capabilities import Capability, detect_capabilities

ROOT = Path(__file__).resolve().parents[2]
LINUX = ROOT / "packaging" / "linux"


def test_udev_rule_matches_the_developer_helper() -> None:
    rule = (LINUX / "udev" / "99-keyless-uinput.rules").read_text()
    script = (ROOT / "scripts" / "setup_uinput_udev.sh").read_text()
    rule_line = next(line for line in rule.splitlines() if line.startswith("KERNEL"))
    assert 'KERNEL=="uinput"' in rule_line
    assert 'TAG+="uaccess"' in rule_line
    assert rule_line in script


def test_desktop_entry_launches_the_ui() -> None:
    parser = configparser.ConfigParser(interpolation=None)
    parser.read(LINUX / "keyless.desktop")
    entry = parser["Desktop Entry"]
    assert entry["Type"] == "Application"
    assert entry["Exec"] == "/usr/bin/keyless ui"
    assert entry["Terminal"] == "false"
    assert "Accessibility" in entry["Categories"]


def test_systemd_unit_is_optional_and_user_scoped() -> None:
    text = (LINUX / "systemd" / "keyless.service").read_text()
    assert "ExecStart=/usr/bin/keyless run" in text
    assert "WantedBy=graphical-session.target" in text


def test_unsupported_platform_reports_honestly() -> None:
    report = detect_capabilities(platform_name="win32")
    assert report.platform == "windows"
    for cap in Capability:
        assert report.status(cap) is CapabilityStatus.UNSUPPORTED_PLATFORM
