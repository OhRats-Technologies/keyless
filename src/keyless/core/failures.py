"""Turn a daemon log into a short, actionable failure report for the shells."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

_ANSI_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")

_TAIL_LINES = 35


@dataclass(frozen=True)
class DaemonFailureReport:
    """User-friendly explanation and stripped log excerpt for a daemon failure."""

    summary: str
    hint: str
    code: int
    log_path: Path
    log_excerpt: str = ""


def _tail(log_path: Path) -> list[str]:
    try:
        raw_lines = log_path.read_text(errors="replace").splitlines()
    except OSError:
        return []
    clean = (_ANSI_RE.sub("", line).rstrip() for line in raw_lines)
    return [line for line in clean if line.strip()][-_TAIL_LINES:]


# Ordered: the first matching signature wins. Each entry is
# (marker, summary, hint) where every marker must appear in the tail.
_SIGNATURES: tuple[tuple[tuple[str, ...], str, str], ...] = (
    (
        ("Failed to open V4L2 capture",),
        "Camera is busy",
        "Close any video call or app using the webcam, or turn on 'Share camera' in Settings.",
    ),
    (
        ("Camera is unavailable or busy",),
        "Camera is busy",
        "Close any video call or app using the webcam, or turn on 'Share camera' in Settings.",
    ),
    (
        ("Camera symlink not found",),
        "Configured camera wasn't found",
        "Check the USB connection and pick your active camera in Settings.",
    ),
    (
        ("SttModelMissing",),
        "Speech model isn't downloaded yet",
        "Open Settings and download the offline speech model.",
    ),
    (
        ("PortAudio",),
        "Microphone couldn't be opened",
        "Choose your microphone in Settings and run Check mic.",
    ),
    (
        ("Error opening InputStream",),
        "Microphone couldn't be opened",
        "Choose your microphone in Settings and run Check mic.",
    ),
)

_ERROR_PREFIXES = ("RuntimeError:", "FileNotFoundError:", "OSError:", "ValueError:")


def inspect_daemon_error(log_path: Path, code: int = 1) -> DaemonFailureReport:
    """Build a human-friendly failure summary and clean log excerpt from ``daemon.log``."""
    tail_lines = _tail(log_path)
    excerpt = "\n".join(tail_lines)
    tail_text = excerpt

    for markers, summary, hint in _SIGNATURES:
        if any(marker in tail_text for marker in markers):
            return DaemonFailureReport(summary, hint, code, log_path, excerpt)

    if "parakeet" in tail_text.lower() and "missing" in tail_text.lower():
        return DaemonFailureReport(
            "Speech model isn't downloaded yet",
            "Open Settings and download the offline speech model.",
            code,
            log_path,
            excerpt,
        )
    if "PermissionError" in tail_text and (
        "uinput" in tail_text.lower() or "remotedesktop" in tail_text.lower()
    ):
        return DaemonFailureReport(
            "Desktop input permission is required",
            "Approve the system Remote Control prompt when starting Keyless (no udev rules needed on Wayland/GNOME/KDE).",
            code,
            log_path,
            excerpt,
        )
    for line in reversed(tail_lines):
        for prefix in _ERROR_PREFIXES:
            if prefix in line:
                detail = line.split(prefix, 1)[1].strip()
                if detail:
                    return DaemonFailureReport(
                        detail,
                        "View recent logs below or copy the error report for troubleshooting.",
                        code,
                        log_path,
                        excerpt,
                    )
    return DaemonFailureReport(
        f"Background service stopped (code {code})",
        "Inspect the recent logs or copy the diagnostic report.",
        code,
        log_path,
        excerpt,
    )
