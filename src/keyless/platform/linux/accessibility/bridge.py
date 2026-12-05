"""Linux AT-SPI2 accessibility facade over the in-process engine or worker."""

from __future__ import annotations

import logging
from typing import Any

from keyless.platform.linux.accessibility.engine import AtspiDirectEngine
from keyless.platform.linux.accessibility.model import (
    DEFAULT_MATCH_THRESHOLD,
    DesktopAccessibleNode,
    match_node,
)
from keyless.platform.linux.accessibility.worker import AtspiSubprocessWorker

logger = logging.getLogger(__name__)


def _node_from_mapping(raw: dict[str, Any]) -> DesktopAccessibleNode:
    return DesktopAccessibleNode(
        node_id=str(raw["node_id"]),
        role=str(raw.get("role", "")),
        name=str(raw.get("name", "")),
        description=str(raw.get("description", "")),
        cx=int(raw.get("cx", 0)),
        cy=int(raw.get("cy", 0)),
        w=int(raw.get("w", 0)),
        h=int(raw.get("h", 0)),
        is_editable=bool(raw.get("is_editable", False)),
        is_clickable=bool(raw.get("is_clickable", True)),
        aliases=[str(alias) for alias in (raw.get("aliases") or [])],
        ordinal=int(raw.get("ordinal", 0)),
    )


class LinuxDesktopAccessibilityBridge:
    """AT-SPI2 bridge for inspecting and clicking native Linux desktop apps."""

    def __init__(self, python_bin: str = "/usr/bin/python3") -> None:
        self._direct: AtspiDirectEngine | None = None
        self._worker: AtspiSubprocessWorker | None = None

        try:
            self._direct = AtspiDirectEngine()
            logger.info("LinuxDesktopAccessibilityBridge initialized in-process.")
        except Exception:
            self._worker = AtspiSubprocessWorker(python_bin=python_bin)
            if self._worker.alive:
                logger.info("LinuxDesktopAccessibilityBridge initialized via %s worker.", python_bin)
            else:
                self._worker = None
                logger.warning("AT-SPI2 unavailable; desktop accessibility fallback disabled.")

    @property
    def available(self) -> bool:
        return self._direct is not None or (self._worker is not None and self._worker.alive)

    def _call(self, method: str, **params: Any) -> dict[str, Any] | None:
        if self._worker is None:
            return None
        response = self._worker.call(method, **params)
        if response and response.get("ok"):
            return response.get("data") or {}
        return None

    def get_active_window_info(self) -> tuple[str, str]:
        """Return ``(app_name, window_title)`` of the currently focused desktop window."""
        if self._direct is not None:
            info = self._direct.get_active_window_info()
            return info.get("app_name", ""), info.get("window_title", "")
        data = self._call("get_active_window_info")
        if data is None:
            return "", ""
        return str(data.get("app_name", "")), str(data.get("window_title", ""))

    def focus_window(self, target_query: str) -> bool:
        """Focus a matching top-level application window through AT-SPI."""
        if self._direct is not None:
            return bool(self._direct.focus_window(target_query))
        data = self._call("focus_window", target_query=target_query)
        return bool((data or {}).get("focused", False))

    def scan_active_window(self, max_nodes: int = 160) -> list[DesktopAccessibleNode]:
        """Return interactive widgets inside the active window and its popups."""
        if self._direct is not None:
            raw_nodes = self._direct.scan_active_window(max_nodes=max_nodes)
        else:
            data = self._call("scan_active_window", max_nodes=max_nodes)
            raw_nodes = list(data or [])
        return [_node_from_mapping(node) for node in raw_nodes]

    def invoke(self, node_id: str, action: str = "click") -> bool:
        if self._direct is not None:
            return bool(self._direct.invoke(node_id, action=action).get("invoked", False))
        data = self._call("invoke", node_id=node_id, action=action)
        return bool((data or {}).get("invoked", False))

    def match_and_execute(
        self,
        target_query: str,
        nodes: list[DesktopAccessibleNode] | None = None,
        gaze_x: float | None = None,
        gaze_y: float | None = None,
        action: str = "click",
        threshold: float = DEFAULT_MATCH_THRESHOLD,
    ) -> tuple[DesktopAccessibleNode, bool] | None:
        """Match ``target_query`` to a widget and invoke it; None when nothing matches."""
        candidates = nodes if nodes is not None else self.scan_active_window()
        best = match_node(
            candidates,
            target_query,
            action=action,
            gaze_x=gaze_x,
            gaze_y=gaze_y,
            threshold=threshold,
        )
        if best is None:
            return None
        return best, self.invoke(best.node_id, action=action)

    def close(self) -> None:
        if self._worker is not None:
            self._worker.close()
            self._worker = None


__all__ = ["LinuxDesktopAccessibilityBridge"]
