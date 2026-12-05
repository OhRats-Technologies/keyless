"""Pointer actions: clicks, icon capture and window anchoring.

Resolution lives in ``keyless.targeting``; this module performs the side
effects of a ranked target: a pointer click, an accessibility invoke, or a
browser-bridge DOM action.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import TYPE_CHECKING

from keyless.input.pointer import DryRunPointerBackend, PointerBackend
from keyless.platform.keys import BUTTON_LEFT, BUTTON_RIGHT
from keyless.routing.commands import ClickIntent, DispatchResult, GazeClick, SaveIcon
from keyless.routing.gaze_tracker import GazeTracker
from keyless.routing.parsing import parse_voice_click_command
from keyless.targeting import RankedTarget, TargetRequest, Tier, dom_ref

if TYPE_CHECKING:
    from keyless.browser.bridge import BrowserBridge
    from keyless.targeting import TargetingService

_EDITABLE_ROLES = frozenset({"textbox", "searchbox", "combobox", "input", "textarea"})
_DOM_SNAP_MAX_DISTANCE_PX = 165.0


class GazeActionExecutor:
    """Side effects that start from the current gaze point or a resolved target."""

    def __init__(
        self,
        pointer: PointerBackend,
        *,
        gaze: GazeTracker,
        targeting: TargetingService | None,
        firefox_bridge: BrowserBridge | None,
        desktop_atspi: object | None,
        on_before_click: Callable[[int, int], None] | None,
    ) -> None:
        self.pointer = pointer
        self.gaze = gaze
        self.targeting = targeting
        self.firefox_bridge = firefox_bridge
        self.desktop_atspi = desktop_atspi
        self.on_before_click = on_before_click
        self._last_anchor_xy: tuple[float, float] | None = None

    def click(self, command: GazeClick, raw: str) -> DispatchResult:
        if self.targeting is not None:
            self.targeting.discard_pending()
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
            self._move_pointer(tx, ty)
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
        if self.targeting is not None and not self.targeting.is_browser_focused():
            return None
        mon_x, mon_y, mon_w, mon_h = (
            self.targeting.monitor_rect(gx, gy)
            if self.targeting is not None
            else (0, 0, 0, 0)
        )
        candidates = bridge.get_dom_candidates(gx, gy, mon_x, mon_y, mon_w, mon_h)
        if not candidates:
            return None
        best = min(candidates, key=lambda c: float(c.gaze_dist_px))
        if float(best.gaze_dist_px) > _DOM_SNAP_MAX_DISTANCE_PX:
            return None
        cx, cy = int(best.screen_x), int(best.screen_y)
        label = best.primary_label or best.tag or "element"
        self._move_pointer(cx, cy)
        if bridge.execute_dom_action(best.dom_id, action="click"):
            return str(label), cx, cy
        return None

    def _spatial_anchor(self) -> tuple[float, float]:
        """Best current region-relevance anchor: live gaze > live pointer > last action > fallback."""
        if self.gaze.has_live_gaze:
            gx, gy, _ = self.gaze.current_state()
            return (float(gx), float(gy))
        pos_fn = getattr(self.pointer, "current_position", None)
        if callable(pos_fn):
            try:
                pos = pos_fn()
                if pos is not None:
                    return (float(pos[0]), float(pos[1]))
            except Exception:
                pass
        if self._last_anchor_xy is not None:
            return self._last_anchor_xy
        gx, gy, _ = self.gaze.current_state()
        return (float(gx), float(gy))

    def click_intent(self, intent: ClickIntent, raw: str) -> DispatchResult | None:
        if self.targeting is None:
            return None
        ax, ay = self._spatial_anchor()
        request = TargetRequest(intent.action, intent.target_query)
        ranked = self.targeting.resolve(request, (ax, ay), has_live_gaze=self.gaze.has_live_gaze)
        if not ranked:
            return DispatchResult(
                "gaze_vlm_miss",
                raw,
                f"No UI target found for {intent.target_query!r}",
            )

        outcome = self._execute(ranked[0], intent)
        if outcome is None:
            return DispatchResult(
                "gaze_vlm_miss",
                raw,
                f"No UI target found for {intent.target_query!r}",
            )
        tx, ty, label = outcome
        self._last_anchor_xy = (float(tx), float(ty))
        return DispatchResult(
            "gaze_vlm_click",
            raw,
            f"{label} -> ({tx}, {ty})",
            payload={
                "action": intent.action,
                "target": intent.target_query,
                "x": tx,
                "y": ty,
                "tier": label,
                "text": intent.text_to_type,
            },
        )

    def _execute(
        self, target: RankedTarget, intent: ClickIntent
    ) -> tuple[int, int, str] | None:
        text = target.candidate.text or target.candidate.role
        if target.tier is Tier.DOM:
            return self._execute_dom(target, intent, text)
        invoked = self._invoke_accessibility(target, intent)
        tx, ty = target.center
        if invoked and intent.action == "click":
            # AXPress already activated the control in the background; notify
            # the agent overlay hook without stealing the hardware mouse.
            if self.on_before_click is not None:
                self.on_before_click(tx, ty)
        else:
            self._move_pointer(tx, ty)
            if self.targeting is not None:
                self._anchor(tx, ty)
            self._pointer_action(intent)
        return tx, ty, f"{target.tier.label} ('{text}')"

    def _execute_dom(
        self, target: RankedTarget, intent: ClickIntent, text: str
    ) -> tuple[int, int, str] | None:
        label = target.tier.label
        if intent.action != "right_click":
            dom_id = dom_ref(target.candidate)
            if (
                dom_id is None
                or self.firefox_bridge is None
                or not self.firefox_bridge.is_connected
            ):
                return None
            clicked = self.firefox_bridge.execute_dom_action(
                dom_id, action=intent.action, text=intent.text_to_type
            )
            if clicked is None:
                return None
            if intent.action == "click" and target.candidate.role.lower() in _EDITABLE_ROLES:
                label += " Focus"
            self._move_pointer(*clicked)
            self._anchor(*clicked)
            return clicked[0], clicked[1], f"{label} ('{text}')"

        tx, ty = target.center
        self._move_pointer(tx, ty)
        self._anchor(tx, ty)
        self.pointer.click(BUTTON_RIGHT)
        return tx, ty, f"{label} ('{text}')"

    def _invoke_accessibility(self, target: RankedTarget, intent: ClickIntent) -> bool:
        if (
            target.tier is not Tier.ACCESSIBILITY
            or self.desktop_atspi is None
            or intent.action not in ("click", "type_into")
        ):
            return False
        action = "type" if intent.action == "type_into" else "click"
        try:
            return bool(self.desktop_atspi.invoke(target.candidate.id, action=action))  # type: ignore[attr-defined]
        except Exception:
            return False

    def _pointer_action(self, intent: ClickIntent) -> None:
        if intent.action == "click":
            self.pointer.click(BUTTON_LEFT)
        elif intent.action == "double_click":
            self.pointer.double_click(BUTTON_LEFT)
        elif intent.action == "right_click":
            self.pointer.click(BUTTON_RIGHT)
        elif intent.action == "type_into":
            self.pointer.click(BUTTON_LEFT)
            if not isinstance(self.pointer, DryRunPointerBackend):
                time.sleep(0.025)
            self.pointer.type_text(intent.text_to_type)

    def _move_pointer(self, x: int, y: int) -> None:
        if self.on_before_click is not None:
            self.on_before_click(x, y)
        self.pointer.move_absolute(x, y)
        if not isinstance(self.pointer, DryRunPointerBackend):
            time.sleep(0.025)

    def _anchor(self, x: int, y: int) -> None:
        if self.firefox_bridge is not None and self.firefox_bridge.is_connected:
            self.firefox_bridge.send_pointer_anchor(x, y)

    def click_tab_text(self, target: str) -> DispatchResult | None:
        clean = target.strip()
        if not clean:
            return None
        from keyless.routing.commands import ClickIntent

        return self.click_intent(ClickIntent("switch_tab", clean), f"tab {clean}")

    def save_icon(self, command: SaveIcon, raw: str) -> DispatchResult | None:
        if self.targeting is None:
            return None
        self.targeting.discard_pending()
        gx, gy, _ = self.gaze.current_state()
        self.targeting.save_icon(command.name, int(gx), int(gy))
        return DispatchResult(
            "save_icon", raw, f"Learned visual icon template for '{command.name}'"
        )

    def sync_window(self, raw: str) -> DispatchResult:
        if self.targeting is not None:
            self.targeting.discard_pending()
        gx, gy, _ = self.gaze.current_state()
        tx, ty = int(gx), int(gy)
        self._anchor(tx, ty)
        self.pointer.move_absolute(tx, ty)
        if not isinstance(self.pointer, DryRunPointerBackend):
            time.sleep(0.02)
            self.pointer.move_relative(1.0, 0.0)
        return DispatchResult(
            "sync_window", raw, f"Anchored browser window origin at ({tx}, {ty})"
        )
