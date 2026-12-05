"""AT-SPI2 Linux accessibility: widget model, direct engine, worker, facade."""

from keyless.platform.linux.accessibility.bridge import LinuxDesktopAccessibilityBridge
from keyless.platform.linux.accessibility.engine import AtspiDirectEngine
from keyless.platform.linux.accessibility.model import (
    DesktopAccessibleNode,
    match_node,
)

__all__ = [
    "AtspiDirectEngine",
    "DesktopAccessibleNode",
    "LinuxDesktopAccessibilityBridge",
    "match_node",
]
