"""Background update checks, release notes, and installers modeled on pingdotgg/t3code."""

from keyless.updater.core import Updater
from keyless.updater.install import (
    InstallMode,
    detect_install_mode,
    parse_sha256sums,
    sha256_file,
)
from keyless.updater.state import (
    TRANSITIONS,
    UpdateInvariantError,
    UpdatePhase,
    UpdateState,
    UpdateTransitionError,
    can_transition,
)
from keyless.updater.version import (
    AUTO_UPDATE_POLL_INTERVAL,
    GITHUB_REPO,
    MIRROR_BASE_URL,
    MIRROR_VERSION_URL,
    RELEASES_API_URL,
    UpdateChannel,
    clean_release_notes,
    compare_semver,
    current_version,
    is_prerelease_version,
    normalize_channel,
)

__all__ = [
    "AUTO_UPDATE_POLL_INTERVAL",
    "GITHUB_REPO",
    "MIRROR_BASE_URL",
    "MIRROR_VERSION_URL",
    "RELEASES_API_URL",
    "TRANSITIONS",
    "InstallMode",
    "UpdateChannel",
    "UpdateInvariantError",
    "UpdatePhase",
    "UpdateState",
    "UpdateTransitionError",
    "Updater",
    "can_transition",
    "clean_release_notes",
    "compare_semver",
    "current_version",
    "detect_install_mode",
    "is_prerelease_version",
    "normalize_channel",
    "parse_sha256sums",
    "sha256_file",
]
