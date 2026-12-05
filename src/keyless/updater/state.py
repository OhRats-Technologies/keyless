"""Explicit updater state machine and its persisted snapshot."""

from __future__ import annotations

import re
from dataclasses import dataclass, field, fields
from enum import Enum
from typing import Any

from keyless.updater.install import InstallMode
from keyless.updater.version import UpdateChannel, current_version


class UpdatePhase(str, Enum):
    IDLE = "idle"
    CHECKING = "checking"
    AVAILABLE = "available"
    DOWNLOADING = "downloading"
    VERIFIED = "verified"
    APPLYING = "applying"
    FAILED = "failed"


class UpdateTransitionError(RuntimeError):
    """Raised when the updater is asked to enter an unreachable phase."""


class UpdateInvariantError(RuntimeError):
    """Raised when a snapshot's fields contradict its phase."""


# Phases that carry a concrete candidate/download. APPLYING is allowed to run
# without one because a source-git install pulls instead of downloading.
_NEEDS_VERSION = frozenset(
    {UpdatePhase.AVAILABLE, UpdatePhase.DOWNLOADING, UpdatePhase.VERIFIED}
)

TRANSITIONS: dict[UpdatePhase, frozenset[UpdatePhase]] = {
    UpdatePhase.IDLE: frozenset({UpdatePhase.CHECKING}),
    UpdatePhase.CHECKING: frozenset(
        {UpdatePhase.AVAILABLE, UpdatePhase.IDLE, UpdatePhase.FAILED}
    ),
    UpdatePhase.AVAILABLE: frozenset(
        {UpdatePhase.DOWNLOADING, UpdatePhase.CHECKING, UpdatePhase.FAILED}
    ),
    UpdatePhase.DOWNLOADING: frozenset(
        {UpdatePhase.VERIFIED, UpdatePhase.AVAILABLE, UpdatePhase.FAILED}
    ),
    UpdatePhase.VERIFIED: frozenset(
        {UpdatePhase.APPLYING, UpdatePhase.DOWNLOADING, UpdatePhase.CHECKING, UpdatePhase.FAILED}
    ),
    UpdatePhase.APPLYING: frozenset({UpdatePhase.IDLE, UpdatePhase.FAILED}),
    UpdatePhase.FAILED: frozenset(
        {UpdatePhase.CHECKING, UpdatePhase.AVAILABLE, UpdatePhase.IDLE}
    ),
}

_LEGACY_PHASES = {
    "up_to_date": UpdatePhase.IDLE,
    "downloaded": UpdatePhase.VERIFIED,
    "error": UpdatePhase.FAILED,
}

_SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def can_transition(current: UpdatePhase, target: UpdatePhase) -> bool:
    return target in TRANSITIONS[current]


def _coerce_phase(value: object) -> UpdatePhase:
    if isinstance(value, UpdatePhase):
        return value
    text = str(value or "idle").strip().lower()
    try:
        return UpdatePhase(text)
    except ValueError:
        return _LEGACY_PHASES.get(text, UpdatePhase.IDLE)


@dataclass
class UpdateState:
    phase: UpdatePhase = UpdatePhase.IDLE
    channel: UpdateChannel = "stable"
    current_version: str = field(default_factory=current_version)
    available_version: str | None = None
    downloaded_version: str | None = None
    downloaded_path: str | None = None
    release_url: str = ""
    released_at: str = ""
    asset_name: str = ""
    asset_url: str = ""
    asset_sha256: str = ""
    release_notes: list[str] = field(default_factory=list)
    checked_at: str | None = None
    download_percent: float | None = None
    install_mode: InstallMode = "wheel"
    message: str = ""
    can_retry: bool = False

    def __post_init__(self) -> None:
        self.phase = _coerce_phase(self.phase)
        self.validate()

    @property
    def status(self) -> str:
        """Serialized phase name; kept for CLI and stored-state compatibility."""
        return self.phase.value

    def validate(self) -> None:
        if self.phase in _NEEDS_VERSION and not self.available_version:
            raise UpdateInvariantError(f"{self.phase.value} needs an available version")
        if self.phase is UpdatePhase.VERIFIED and not (
            self.downloaded_path and self.downloaded_version
        ):
            raise UpdateInvariantError("verified update needs a downloaded path and version")
        if self.download_percent is not None and not 0.0 <= self.download_percent <= 100.0:
            raise UpdateInvariantError("download percent must be within 0..100")
        if self.asset_sha256 and not _SHA256_RE.fullmatch(self.asset_sha256):
            raise UpdateInvariantError("asset sha256 must be 64 hex characters")

    def transition(self, target: UpdatePhase) -> None:
        if not can_transition(self.phase, target):
            raise UpdateTransitionError(f"cannot go from {self.phase.value} to {target.value}")
        self.phase = target
        self.validate()

    def to_dict(self) -> dict[str, Any]:
        payload = {item.name: getattr(self, item.name) for item in fields(self) if item.name != "phase"}
        payload["status"] = self.phase.value
        return payload

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> UpdateState:
        known = {item.name for item in fields(cls)}
        payload = {key: value for key, value in data.items() if key in known and key != "phase"}
        return cls(phase=_coerce_phase(data.get("status", data.get("phase"))), **payload)
