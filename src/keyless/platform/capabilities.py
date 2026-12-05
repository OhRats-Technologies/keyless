"""Capability and permission enums plus the one report used by the UI and `doctor`.

Each row comes from an explicit probe; nothing is assumed from the OS name alone.
The probe implementations live next to the OS they describe (``probes.py`` for
Linux, ``probes_macos.py`` for macOS) and are imported statically so a deleted
module can never be reached by a dynamic ``__import__`` string.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Callable, Mapping

from keyless.platform.base import (
    CapabilityInfo,
    CapabilityStatus,
    Permission,
    PermissionInfo,
    PermissionState,
)


class Capability(str, Enum):
    """Every capability the UI or `doctor` can render a row for."""

    POINTER = "pointer"
    HOTKEY = "hotkey"
    CAMERAS = "cameras"
    CAMERA_CONTROLS = "camera_controls"
    AUDIO = "audio"
    STT = "stt"
    SCREEN_CAPTURE = "screen_capture"
    ACCESSIBILITY = "accessibility"
    PERMISSIONS = "permissions"
    BROWSER_BRIDGE = "browser_bridge"
    KEYCHAIN = "keychain"
    LLM_PROVIDER = "llm_provider"
    CUA_DRIVER = "cua_driver"


@dataclass
class CapabilityReport:
    """Named capability rows plus the permission rows that explain them."""

    platform: str
    items: dict[str, CapabilityInfo] = field(default_factory=dict)
    permissions: dict[str, PermissionInfo] = field(default_factory=dict)
    paths: dict[str, str] = field(default_factory=dict)

    def get(self, capability: Capability | str) -> CapabilityInfo | None:
        return self.items.get(_capability_name(capability))

    def status(self, capability: Capability | str) -> CapabilityStatus:
        info = self.get(capability)
        return info.status if info is not None else CapabilityStatus.UNAVAILABLE

    def set(self, info: CapabilityInfo) -> None:
        capability = Capability(info.name)
        self.items[capability.value] = info

    def permission(self, permission: Permission | str) -> PermissionInfo | None:
        return self.permissions.get(_permission_name(permission))

    def set_permission(self, permission: Permission, info: PermissionInfo) -> None:
        self.permissions[permission.value] = info

    def as_dict(self) -> dict[str, object]:
        return {
            "platform": self.platform,
            "paths": dict(self.paths),
            "capabilities": {
                name: {
                    "status": info.status.value,
                    "detail": info.detail,
                    "permission": info.permission.value if info.permission else None,
                    "action": info.action,
                }
                for name, info in self.items.items()
            },
            "permissions": {
                name: {
                    "state": info.state.value,
                    "detail": info.detail,
                    "action": info.action,
                }
                for name, info in self.permissions.items()
            },
        }


def _capability_name(capability: Capability | str) -> str:
    return capability.value if isinstance(capability, Capability) else capability


def _permission_name(permission: Permission | str) -> str:
    return permission.value if isinstance(permission, Permission) else permission


def unavailable_report(platform: str) -> CapabilityReport:
    """Honest report for a host this build does not implement."""
    report = CapabilityReport(platform=platform)
    detail = f"{platform} is not a supported host in this build (Linux and macOS are)."
    for capability in Capability:
        report.set(
            CapabilityInfo(
                name=capability.value,
                status=CapabilityStatus.UNSUPPORTED_PLATFORM,
                detail=detail,
            )
        )
    for permission in Permission:
        report.set_permission(
            permission,
            PermissionInfo(permission.value, PermissionState.UNKNOWN, detail),
        )
    return report


def detect_capabilities(
    *,
    env: Mapping[str, str] | None = None,
    platform_name: str | None = None,
    sounddevice_module: object | None = None,
    paths: object | None = None,
    cua_status: Callable[[], Mapping[str, object]] | None = None,
) -> CapabilityReport:
    """Probe the host and return the shared capability report.

    ``cua_status`` is the optional ``keyless.platform.cua.runtime.status`` seam; the
    app layer supplies it so this module never imports a higher layer.
    """
    from keyless.platform import probes, probes_macos
    from keyless.platform.router import current_host

    host = current_host(platform_name)
    if host == "linux":
        report = probes.detect_linux(
            env=env, sounddevice_module=sounddevice_module, cua_status=cua_status
        )
    elif host == "macos":
        report = probes_macos.detect(cua_status=cua_status)
    else:
        report = unavailable_report(host)

    if paths is not None and hasattr(paths, "as_dict"):
        report.paths = paths.as_dict()  # type: ignore[union-attr]
    return report
