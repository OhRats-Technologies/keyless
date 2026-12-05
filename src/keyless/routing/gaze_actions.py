"""Pointer and gaze-point actions: clicks, icon capture and window anchoring."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from keyless.input.keys import BUTTON_LEFT, BUTTON_RIGHT
from keyless.input.pointer import DryRunPointerBackend, PointerBackend
from keyless.ipc.firefox_bridge import FirefoxDOMBridge
from keyless.routing.commands import (
    ClickIntent,
    DispatchResult,
    GazeClick,
    SaveIcon,
)
from keyless.routing.gaze_tracker import GazeTracker
from keyless.routing.parsing import parse_voice_click_command

if TYPE_CHECKING:
    from keyless.routing.gaze_clicker import GazeVLMClicker


class GazeActionExecutor:
    """Side effects that start from the current gaze point or a text target."""

    def __init__(
        self,
        pointer: PointerBackend,
        *,
        gaze: GazeTracker,
        clicker: GazeVLMClicker | None,
        firefox_bridge: FirefoxDOMBridge | None,
        on_before_click: Callable[[int, int], None] | None,
    ) -> None:
        self.pointer = pointer
        self.gaze = gaze
        self.clicker = clicker
        self.firefox_bridge = firefox_bridge
        self.on_before_click = on_before_click

    def click(self, command: GazeClick, raw: str) -> DispatchResult:
        if self.clicker is not None:
            self.clicker.clear_pending_snapshot()
        where = "at pointer"
        if self.gaze.has_live_gaze:
            gx, gy, _ = self.gaze.current_state()
            tx, ty = int(gx), int(gy)
            dom_click = (
                self._dom_click_under_gaze(gx, gy, tx, ty)
                if command.button == BUTTON_LEFT and not command.double
                else None
            )
            if dom_click is not None:
                label, cx, cy = dom_click
                return DispatchResult(
                    "deterministic", raw, f"click_dom ({label}) at ({cx}, {cy})"
                )
            if self.on_before_click is not None:
                self.on_before_click(tx, ty)
            self.pointer.move_absolute(tx, ty)
            if not isinstance(self.pointer, DryRunPointerBackend):
                time.sleep(0.025)
            where = f"at gaze ({tx}, {ty})"
        if command.double:
            self.pointer.double_click(command.button)
        else:
            self.pointer.click(command.button)
        return DispatchResult("deterministic", raw, f"{command.action} {where}")

    def _dom_click_under_gaze(
        self, gx: float, gy: float, tx: int, ty: int
    ) -> tuple[str, int, int] | None:
        bridge = self.firefox_bridge
        if bridge is None or not bridge.is_connected:
            return None
        if self.clicker is not None and not self.clicker._is_firefox_active():
            return None
        mon_x, mon_y, mon_w, mon_h = (
            self.clicker._monitor_rect(gx, gy)
            if self.clicker is not None
            else (0, 0, 0, 0)
        )
        cands = bridge.get_dom_candidates(gx, gy, mon_x, mon_y, mon_w, mon_h)
        if not cands:
            return None
        best = min(cands, key=lambda c: float(getattr(c, "gaze_dist_px", 9999.0)))
        if float(getattr(best, "gaze_dist_px", 9999.0)) > 165.0:
            return None
        cx = int(getattr(best, "screen_x", getattr(best, "center_x", tx)))
        cy = int(getattr(best, "screen_y", getattr(best, "center_y", ty)))
        label = (
            getattr(best, "primary_label", "")
            or getattr(best, "label", "")
            or getattr(best, "tag", "element")
        )
        if self.on_before_click is not None:
            self.on_before_click(cx, cy)
        self.pointer.move_absolute(cx, cy)
        dom_click_fn = getattr(
            bridge,
            "execute_dom_action",
            getattr(bridge, "click_candidate", None),
        )
        if dom_click_fn is not None and dom_click_fn(best.dom_id, action="click"):
            return str(label), cx, cy
        return None

    def click_intent(self, intent: ClickIntent, raw: str) -> DispatchResult | None:
        if self.clicker is None:
            return None
        gx, gy, feat = self.gaze.current_state()
        res = self.clicker.resolve_voice_target(intent, gx, gy, feat)
        if res is None:
            return DispatchResult(
                "gaze_vlm_miss",
                raw,
                f"No UI target found for {intent.target_query!r}",
            )

        resolved_intent, (tx, ty), tier_info = res
        if self.on_before_click is not None:
            self.on_before_click(tx, ty)
        self.pointer.move_absolute(tx, ty)
        if (
            self.firefox_bridge is not None
            and self.firefox_bridge.is_connected
            and hasattr(self.firefox_bridge, "send_pointer_anchor")
        ):
            self.firefox_bridge.send_pointer_anchor(tx, ty)
        if not isinstance(self.pointer, DryRunPointerBackend):
            time.sleep(0.025)

        already_executed = tier_info.startswith("Tier-0 Firefox DOM (") or (
            resolved_intent.action == "click"
            and tier_info.startswith("Tier-0.5 Desktop AT-SPI (")
            and "invoked=True)" in tier_info
        )
        if not already_executed:
            if resolved_intent.action == "click":
                self.pointer.click(BUTTON_LEFT)
            elif resolved_intent.action == "double_click":
                self.pointer.double_click(BUTTON_LEFT)
            elif resolved_intent.action == "right_click":
                self.pointer.click(BUTTON_RIGHT)
            elif resolved_intent.action == "type_into":
                self.pointer.click(BUTTON_LEFT)
                if not isinstance(self.pointer, DryRunPointerBackend):
                    time.sleep(0.025)
                self.pointer.type_text(resolved_intent.text_to_type)

        return DispatchResult(
            "gaze_vlm_click",
            raw,
            f"{tier_info} -> ({tx}, {ty})",
            payload={
                "action": resolved_intent.action,
                "x": tx,
                "y": ty,
                "tier": tier_info,
                "text": resolved_intent.text_to_type,
            },
        )

    def click_tab_text(self, target: str) -> DispatchResult | None:
        transcript = f"click {target}"
        intent = parse_voice_click_command(transcript)
        if intent is None:
            return None
        return self.click_intent(intent, transcript)

    def save_icon(self, command: SaveIcon, raw: str) -> DispatchResult | None:
        if self.clicker is None:
            return None
        self.clicker.clear_pending_snapshot()
        gx, gy, _ = self.gaze.current_state()
        cx, cy = int(gx), int(gy)
        det = self.clicker.detector
        x0, y0 = max(0, cx - 22), max(0, cy - 22)
        if det._capture_fn is not None:
            patch = det._capture_fn(x0, y0, 44, 44)
        else:
            patch = det.capturer.capture_rect(x0, y0, 44, 44)
        det.icon_bank.save_icon_patch(command.name, patch)
        return DispatchResult(
            "save_icon", raw, f"Learned visual icon template for '{command.name}'"
        )

    def sync_window(self, raw: str) -> DispatchResult:
        if self.clicker is not None:
            self.clicker.clear_pending_snapshot()
        gx, gy, _ = self.gaze.current_state()
        tx, ty = int(gx), int(gy)
        if (
            self.firefox_bridge is not None
            and self.firefox_bridge.is_connected
            and hasattr(self.firefox_bridge, "send_pointer_anchor")
        ):
            self.firefox_bridge.send_pointer_anchor(tx, ty)
        self.pointer.move_absolute(tx, ty)
        if not isinstance(self.pointer, DryRunPointerBackend):
            time.sleep(0.02)
            self.pointer.move_relative(1.0, 0.0)
        return DispatchResult(
            "sync_window", raw, f"Anchored Firefox window origin at ({tx}, {ty})"
        )
