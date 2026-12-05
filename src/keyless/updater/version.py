"""Version parsing, channel selection, and release-note cleanup."""

from __future__ import annotations

import re
from datetime import timedelta
from importlib.metadata import PackageNotFoundError, version as pkg_version
from pathlib import Path
from typing import Literal

GITHUB_REPO = "OhRats-Technologies/keyless"
RELEASES_API_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases"
MIRROR_VERSION_URL = "https://keyless.ohrats.party/releases/version.json"
MIRROR_BASE_URL = "https://keyless.ohrats.party/releases"

AUTO_UPDATE_POLL_INTERVAL = timedelta(hours=4)

UpdateChannel = Literal["stable", "prerelease"]

_PRERELEASE_RE = re.compile(r"-(?:nightly|preview|alpha|beta|rc)(?:[.\-]|$)", re.IGNORECASE)
_SEMVER_RE = re.compile(
    r"^v?(?P<major>\d+)\.(?P<minor>\d+)\.(?P<patch>\d+)"
    r"(?:-(?P<pre>[0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$"
)


def current_version() -> str:
    """Return the running Keyless version from metadata or pyproject fallback."""
    try:
        return pkg_version("keyless")
    except PackageNotFoundError:
        pyproject = Path(__file__).resolve().parents[3] / "pyproject.toml"
        if pyproject.exists():
            m = re.search(r'^version\s*=\s*"([^"]+)"', pyproject.read_text(), flags=re.MULTILINE)
            if m:
                return m.group(1)
    return "0.1.0"


def is_prerelease_version(version: str) -> bool:
    cleaned = version.strip().lstrip("v")
    return bool(_PRERELEASE_RE.search(cleaned)) or "-" in cleaned


def _parse_semver(version: str) -> tuple[int, int, int, tuple[tuple[int, int | str], ...]] | None:
    m = _SEMVER_RE.match(version.strip())
    if not m:
        return None
    pre = m.group("pre")
    if not pre:
        return (int(m.group("major")), int(m.group("minor")), int(m.group("patch")), ())
    parts: list[tuple[int, int | str]] = []
    for token in pre.split("."):
        if token.isdigit():
            parts.append((0, int(token)))
        else:
            parts.append((1, token.lower()))
    return (int(m.group("major")), int(m.group("minor")), int(m.group("patch")), tuple(parts))


def compare_semver(left: str, right: str) -> int:
    """Return -1 if left < right, 0 if equal, +1 if left > right."""
    a = _parse_semver(left)
    b = _parse_semver(right)
    if a is None or b is None:
        la, lb = left.strip().lstrip("v"), right.strip().lstrip("v")
        return (la > lb) - (la < lb)
    if a[:3] != b[:3]:
        return 1 if a[:3] > b[:3] else -1
    if not a[3] and not b[3]:
        return 0
    if not a[3]:
        return 1
    if not b[3]:
        return -1
    return 1 if a[3] > b[3] else (-1 if a[3] < b[3] else 0)


def normalize_channel(channel: str | None) -> UpdateChannel:
    return "prerelease" if (channel or "").strip().lower() == "prerelease" else "stable"


def clean_release_notes(body: str | None, *, max_items: int = 8, max_len: int = 180) -> list[str]:
    """Filter GitHub release markdown into clean user-facing bullets (t3code style)."""
    if not body:
        return []
    items: list[str] = []
    for raw in body.splitlines():
        line = raw.strip()
        if not line:
            continue
        plain = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", line)
        plain = re.sub(r"\*\*([^*]+)\*\*", r"\1", plain).strip()
        low = plain.lower().strip("#*` ")
        if (
            not low
            or low in ("what's changed", "whats changed", "changelog")
            or low.startswith("full changelog:")
            or low.startswith("compare:")
            or "/compare/" in low
        ):
            continue
        if plain.startswith("#"):
            continue
        plain = re.sub(r"^[-*]\s+", "", plain)
        plain = re.sub(r"\s*\((?:#\d+(?:,\s*)?)+\)\.?$", "", plain).strip()
        if not plain:
            continue
        if len(plain) > max_len:
            plain = plain[: max_len - 3].rstrip() + "..."
        items.append(plain)
        if len(items) >= max_items:
            break
    return items
