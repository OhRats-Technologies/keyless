"""Platform package: shared protocols and per-OS implementations."""

from keyless.platform.base import (
    AccessibilityBridge,
    CameraInfo,
    CapabilityInfo,
    CapabilityStatus,
    DisplayLayout,
    DisplayTopology,
    MonitorInfo,
    NotSupportedError,
    Permission,
    PermissionInfo,
    PermissionState,
    PointerBackend,
    normalize_display_topology,
    topologies_from_layout,
)

__all__ = [
    "AccessibilityBridge",
    "CameraInfo",
    "CapabilityInfo",
    "CapabilityStatus",
    "DisplayLayout",
    "DisplayTopology",
    "MonitorInfo",
    "NotSupportedError",
    "Permission",
    "PermissionInfo",
    "PermissionState",
    "PointerBackend",
    "normalize_display_topology",
    "topologies_from_layout",
]
