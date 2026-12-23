"""Pure LLM natural-language router: every utterance is interpreted by the LLM.

All regex/prefix/filler/keyword command-parsing heuristics are removed. Every
spoken utterance is sent directly to ``LLMAgent.route_voice_intent(...)`` with
current screen state (active app, numbered UI elements, open tabs, recent actions,
and optional screenshot), and the returned structured intent(s) are executed via
``CommandExecutor`` or locked DOM/accessibility handles.
"""

from __future__ import annotations

import logging
import time
from collections import deque
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

import numpy as np

from keyless.browser.bridge import BrowserBridge
from keyless.input.pointer import DryRunPointerBackend, PointerBackend
from keyless.platform.keys import BUTTON_LEFT, BUTTON_MIDDLE, BUTTON_RIGHT
from keyless.routing.commands import (
    KEY_BINDINGS,
    Ask,
    ClickIntent,
    DictateText,
    DispatchResult,
    FocusApp,
    GazeClick,
    KeyAction,
    Media,
    NewTab,
    Scroll,
    ScrollCommand,
    SwitchTab,
    Terminal,
    TypeText,
    WindowControl,
    WindowCycle,
    WindowSnap,
)
from keyless.routing.executor import CommandExecutor, SideEffectExecutor
from keyless.routing.silent_screen import ScreenStateSnapshot, collect_screen_state

if TYPE_CHECKING:
    from keyless.browser.runtime import BrowserRuntime
    from keyless.routing.llm import LLMAgent
    from keyless.targeting import TargetingService

logger = logging.getLogger(__name__)

_BUTTON_MAP = {
    "left": BUTTON_LEFT,
    "right": BUTTON_RIGHT,
    "middle": BUTTON_MIDDLE,
}

_MEDIA_FALLBACK_KEYS: dict[str, tuple[str, str]] = {
    "play": ("play", "PLAYPAUSE"),
    "pause": ("pause", "PLAYPAUSE"),
    "resume": ("resume", "PLAYPAUSE"),
    "mute": ("mute", "MUTE"),
    "unmute": ("unmute", "MUTE"),
    "fullscreen": ("fullscreen", "F"),
    "exit_fullscreen": ("exit_fullscreen", "ESC"),
}

_KEY_ALIASES: dict[str, str] = {
    "enter": "enter",
    "return": "enter",
    "escape": "escape",
    "esc": "escape",
    "tab": "tab",
    "space": "space",
    "backspace": "backspace",
    "copy": "copy",
    "paste": "paste",
    "cut": "cut",
    "undo": "undo",
    "redo": "redo",
    "select_all": "select all",
    "delete_line": "delete line",
    "page_up": "page up",
    "page_down": "page down",
    "overview": "overview",
    "next_workspace": "next workspace",
    "prev_workspace": "previous workspace",
}


class VoiceCommandRouter:
    """Routes natural-language utterances strictly through the configured LLM."""

    def __init__(
        self,
        pointer: PointerBackend,
        llm_agent: LLMAgent | None = None,
        gaze_provider: Callable[[], tuple[float, float] | None] | None = None,
        dictate_unprefixed: bool = False,
        targeting: TargetingService | None = None,
        gaze_state_provider: Callable[
            [], tuple[float, float, np.ndarray | None] | None
        ]
        | None = None,
        on_before_click: Callable[[int, int], None] | None = None,
        firefox_bridge: BrowserBridge | None = None,
        browser_runtime: BrowserRuntime | None = None,
        executor: CommandExecutor | None = None,
        system1: object | None = None,
    ) -> None:
        self.pointer = pointer
        self.llm_agent = llm_agent
        self.system1 = system1
        self.dictate_unprefixed = dictate_unprefixed
        self.targeting = targeting
        self.on_before_click = on_before_click
        self.browser_runtime = browser_runtime
        self._dry_run = isinstance(pointer, DryRunPointerBackend)
        self.firefox_bridge = (
            firefox_bridge
            if firefox_bridge is not None
            else (targeting.dom_bridge if targeting is not None else None)
        )
        self._executor: CommandExecutor = executor or SideEffectExecutor(
            pointer,
            llm_agent=llm_agent,
            targeting=targeting,
            gaze_provider=gaze_provider,
            gaze_state_provider=gaze_state_provider,
            on_before_click=on_before_click,
            firefox_bridge=self.firefox_bridge,
        )
        self.recent_actions: deque[str] = deque(maxlen=6)

    def _current_gaze_xy(self) -> tuple[float, float] | None:
        gaze = getattr(self._executor, "gaze", None)
        if gaze is not None and getattr(gaze, "has_live_gaze", False):
            gx, gy, _ = gaze.current_state()
            return (float(gx), float(gy))
        pos_fn = getattr(self.pointer, "current_position", None)
        if callable(pos_fn):
            try:
                pos = pos_fn()
                if pos is not None:
                    return (float(pos[0]), float(pos[1]))
            except Exception:
                pass
        return None

    def _capture_context(self) -> tuple[ScreenStateSnapshot, bytes | None]:
        gaze_xy = self._current_gaze_xy()
        monitor_rect = (
            self.targeting.monitor_rect(gaze_xy[0], gaze_xy[1])
            if (self.targeting is not None and gaze_xy is not None and hasattr(self.targeting, "monitor_rect"))
            else None
        )
        snapshot = collect_screen_state(
            gaze_xy=gaze_xy,
            targeting=self.targeting,
            browser_bridge=self.firefox_bridge,
            monitor_rect=monitor_rect,
            include_screenshot=False,
            allow_ocr_fallback=False,
        )
        screenshot: bytes | None = None
        provider = getattr(self.llm_agent, "provider", None) if self.llm_agent is not None else None
        caps = getattr(provider, "capabilities", None)
        if (
            self.targeting is not None
            and caps is not None
            and getattr(caps, "image_input", False)
            and hasattr(self.targeting, "capture_screenshot_png")
        ):
            try:
                screenshot = self.targeting.capture_screenshot_png()
            except Exception:
                screenshot = None
        return snapshot, screenshot

    def dispatch(self, transcript: str) -> DispatchResult:
        """Send natural-language speech directly to the LLM and execute its structured plan."""
        raw = transcript.strip()
        if not raw:
            self._clear_pending()
            return DispatchResult("empty", raw, "Ignored empty transcript.")

        if self.llm_agent is None:
            self._clear_pending()
            if self.dictate_unprefixed:
                res = self._executor.execute(DictateText(raw + " "), raw=raw, norm=raw.lower())
                if res is not None:
                    return res
            return DispatchResult(
                "llm_unavailable",
                raw,
                "No LLM provider configured; natural-language routing requires an LLM.",
            )

        snapshot, screenshot = self._capture_context()
        numbered_elements = [
            {
                "id": idx,
                **{
                    k: v
                    for k, v in el.items()
                    if k in ("source", "label", "role", "dist_px", "is_editable") and v is not None
                },
            }
            for idx, el in enumerate(snapshot.ui_elements[:20], start=1)
        ]
        browser_running = bool(
            self.browser_runtime is not None
            and getattr(getattr(self.browser_runtime, "agent", None), "is_running", False)
        )
        try:
            plan = self.llm_agent.route_voice_intent(
                raw,
                active_app=snapshot.active_app,
                window_title=snapshot.window_title,
                ui_elements=numbered_elements,
                open_tabs=list(snapshot.open_tabs),
                recent_actions=list(self.recent_actions),
                browser_running=browser_running,
                screenshot_png=screenshot,
            )
        except Exception as exc:
            self._clear_pending()
            logger.debug("LLM natural-language routing failed: %s", exc)
            return DispatchResult("llm_error", raw, f"LLM routing failed: {exc}")

        self._clear_pending()
        raw_actions = plan.get("actions") if isinstance(plan, dict) else None
        actions: list[dict[str, Any]] = (
            [a for a in raw_actions if isinstance(a, dict)]
            if isinstance(raw_actions, list)
            else ([plan] if isinstance(plan, dict) else [])
        )
        if not actions:
            return DispatchResult("ignored", raw, "LLM returned no action.")

        results: list[DispatchResult] = []
        pause_s = 0.0 if self._dry_run else 0.12
        for idx, item in enumerate(actions):
            res = self.execute_llm_plan(item, raw=raw, snapshot=snapshot)
            results.append(res)
            if idx + 1 < len(actions) and pause_s > 0.0:
                time.sleep(pause_s)

        if len(results) == 1:
            return results[0]
        return DispatchResult(
            results[-1].route,
            raw,
            " -> ".join(f"{r.route}:{r.detail}" for r in results),
            payload={"steps": [r.__dict__ for r in results]},
        )

    def _execute_element_by_id(
        self,
        element_id: int,
        *,
        button: str = "left",
        text_to_type: str = "",
        expected_target: str = "",
        raw: str = "",
        snapshot: ScreenStateSnapshot | None = None,
    ) -> DispatchResult | None:
        if snapshot is None or not (1 <= element_id <= len(snapshot.ui_elements)):
            return None
        el = snapshot.ui_elements[element_id - 1]
        label = str(el.get("label") or "element")
        role = str(el.get("role") or "").strip().lower()
        dom_id = el.get("dom_id")
        node_id = str(el.get("node_id") or "")
        tx, ty = el.get("x"), el.get("y")

        # Guard against the LLM picking a stale/unrelated element_id (e.g. #1 window frame "Keyless")
        # when the user asked for a different spoken target; fall through to OCR/VLM targeting.
        if expected_target and label:
            from rapidfuzz import fuzz

            exp_l = expected_target.strip().lower()
            lbl_l = label.strip().lower()
            if (
                exp_l not in lbl_l
                and lbl_l not in exp_l
                and max(fuzz.partial_ratio(exp_l, lbl_l), fuzz.token_set_ratio(exp_l, lbl_l)) < 55
            ):
                logger.info(
                    "Ignoring mismatched element_id=%d (%r) for requested target %r; falling back to targeting.",
                    element_id,
                    label,
                    expected_target,
                )
                return None

        # 1. Browser DOM element
        if (
            dom_id is not None
            and self.firefox_bridge is not None
            and getattr(self.firefox_bridge, "is_connected", False)
            and button != "right"
        ):
            dom_action = (
                "type_into"
                if text_to_type
                else ("double_click" if button == "double" else "click")
            )
            hit = self.firefox_bridge.execute_dom_action(
                int(dom_id), action=dom_action, text=text_to_type
            )
            if hit is not None:
                hx, hy = int(hit[0]), int(hit[1])
                if self.on_before_click is not None:
                    self.on_before_click(hx, hy)
                self.pointer.move_absolute(hx, hy)
                return DispatchResult(
                    "llm_dom_click",
                    raw,
                    f"DOM {dom_action} '{label}' at ({hx}, {hy})",
                    payload={"target": label, "x": hx, "y": hy, "element_id": element_id},
                )

        # 2. Native accessibility node invoke (left click on interactive roles only)
        _container_roles = {"frame", "window", "application", "panel", "filler", "document frame", "scroll pane"}
        desktop_ax = getattr(self.targeting, "desktop_atspi", None) if self.targeting is not None else None
        if node_id and role not in _container_roles and desktop_ax is not None and button == "left" and not text_to_type:
            invoke = getattr(desktop_ax, "invoke", None) or getattr(desktop_ax, "_invoke", None)
            if callable(invoke):
                try:
                    if invoke(node_id, action="click"):
                        if tx is not None and ty is not None:
                            if self.on_before_click is not None:
                                self.on_before_click(int(tx), int(ty))
                            self.pointer.move_absolute(int(tx), int(ty))
                        return DispatchResult(
                            "llm_ax_click",
                            raw,
                            f"Invoked '{label}'",
                            payload={"target": label, "x": tx, "y": ty, "element_id": element_id},
                        )
                except Exception:
                    pass

        # 3. Direct coordinates of the LLM-chosen element
        if tx is not None and ty is not None:
            ix, iy = int(round(float(tx))), int(round(float(ty)))
            if self.on_before_click is not None:
                self.on_before_click(ix, iy)
            self.pointer.move_absolute(ix, iy)
            if not self._dry_run:
                time.sleep(0.025)
            if button == "double":
                self.pointer.double_click(BUTTON_LEFT)
            elif button == "right":
                self.pointer.click(BUTTON_RIGHT)
            else:
                self.pointer.click(BUTTON_LEFT)
            if text_to_type:
                if not self._dry_run:
                    time.sleep(0.025)
                self.pointer.type_text(text_to_type)
            return DispatchResult(
                "llm_target_click",
                raw,
                f"Clicked '{label}' at ({ix}, {iy})",
                payload={"target": label, "x": ix, "y": iy, "element_id": element_id},
            )
        return None

    def execute_llm_plan(
        self,
        plan: dict[str, Any],
        *,
        raw: str = "",
        snapshot: ScreenStateSnapshot | None = None,
    ) -> DispatchResult:
        """Execute one structured LLM intent dict without any text heuristics."""
        intent = str(plan.get("intent") or "").strip().lower()
        target = str(plan.get("target") or "").strip()
        text = str(plan.get("text") or "").strip()
        button = str(plan.get("button") or "left").strip().lower()
        raw_eid = plan.get("element_id")
        element_id: int | None = None
        if raw_eid is not None and not isinstance(raw_eid, bool):
            try:
                eid = int(raw_eid)
                if eid > 0:
                    element_id = eid
            except (TypeError, ValueError):
                pass

        res = self._dispatch_structured_intent(
            intent=intent,
            plan=plan,
            target=target,
            text=text,
            button=button,
            element_id=element_id,
            raw=raw or intent,
            snapshot=snapshot,
        )
        if res.route not in ("ignored", "empty", "llm_error", "llm_unavailable"):
            self.recent_actions.append(f"{intent}:{target or text or res.detail}"[:80])
        return res

    def _dispatch_structured_intent(
        self,
        *,
        intent: str,
        plan: dict[str, Any],
        target: str,
        text: str,
        button: str,
        element_id: int | None,
        raw: str,
        snapshot: ScreenStateSnapshot | None,
    ) -> DispatchResult:
        if not intent or intent == "ignore":
            return DispatchResult("ignored", raw, "Ignored by LLM.")

        if intent == "click_target":
            if element_id is not None:
                direct = self._execute_element_by_id(
                    element_id,
                    button=button,
                    expected_target=target,
                    raw=raw,
                    snapshot=snapshot,
                )
                if direct is not None:
                    return direct
            if target:
                act = "double_click" if button == "double" else ("right_click" if button == "right" else "click")
                out = self._executor.execute(ClickIntent(act, target), raw=raw, norm=raw.lower())
                if out is not None:
                    return out
            return DispatchResult("gaze_vlm_miss", raw, f"No UI target found for {target!r}")

        if intent == "click_here":
            is_double = button == "double"
            btn_code = _BUTTON_MAP.get(button, BUTTON_LEFT)
            act_name = "double_click" if is_double else f"click_{button}"
            out = self._executor.execute(GazeClick(act_name, btn_code, is_double), raw=raw, norm=raw.lower())
            return out or DispatchResult("llm_click", raw, act_name)

        if intent == "type_into":
            if element_id is not None:
                direct = self._execute_element_by_id(
                    element_id,
                    button="left",
                    text_to_type=text,
                    expected_target=target,
                    raw=raw,
                    snapshot=snapshot,
                )
                if direct is not None:
                    return direct
            if target and text:
                out = self._executor.execute(
                    ClickIntent("type_into", target, text), raw=raw, norm=raw.lower()
                )
                if out is not None:
                    return out
            if text:
                out = self._executor.execute(TypeText(text), raw=raw, norm=raw.lower())
                if out is not None:
                    return out
            return DispatchResult("gaze_vlm_miss", raw, f"Could not type into {target!r}")

        if intent == "type_text":
            out = self._executor.execute(TypeText(text), raw=raw, norm=raw.lower())
            return out or DispatchResult("type", raw, f"Typed {len(text)} chars")

        if intent == "scroll":
            direction = str(plan.get("direction") or "down").lower()
            if direction not in ("down", "up", "left", "right", "top", "bottom"):
                direction = "down"
            amount = str(plan.get("amount") or "normal").lower()
            if amount not in ("small", "normal", "large"):
                amount = "normal"
            continuous = str(plan.get("continuous") or "").lower()
            if continuous not in ("", "start", "stop", "faster", "slower"):
                continuous = ""
            if direction == "top":
                ticks = 25
            elif direction == "bottom":
                ticks = -25
            elif continuous:
                ticks = 0
            else:
                mag = 3 if amount == "small" else (11 if amount == "large" else 6)
                ticks = mag if direction in ("up", "left") else -mag
            cmd = Scroll(ScrollCommand(direction=direction, amount=amount, continuous=continuous, wheel_ticks=ticks))  # type: ignore[arg-type]
            out = self._executor.execute(cmd, raw=raw, norm="")
            return out or DispatchResult("scroll", raw, f"scroll:{direction}")

        if intent == "switch_tab" and target:
            out = self._executor.execute(SwitchTab(target), raw=raw, norm=f"go to tab {target}")
            return out or DispatchResult("tab_switch", raw, f"Switched tab: {target}")

        if intent == "new_tab":
            query = str(plan.get("query") or plan.get("url") or target or "").strip() or None
            out = self._executor.execute(NewTab(query), raw=raw, norm="new tab")
            return out or DispatchResult("tab_new", raw, f"New tab ({query or 'blank'})")

        if intent in ("close_tab", "next_tab", "prev_tab", "go_back", "go_forward"):
            key_phrase = {
                "close_tab": "close tab",
                "next_tab": "next tab",
                "prev_tab": "previous tab",
                "go_back": "go back",
                "go_forward": "go forward",
            }[intent]
            out = self._executor.execute(KEY_BINDINGS[key_phrase], raw=raw, norm=key_phrase)
            return out or DispatchResult("deterministic", raw, intent)

        if intent == "reload":
            if self.browser_runtime is not None and self.browser_runtime.run_fast_action("reload"):
                return DispatchResult("browser", raw, "Reloaded tab")
            out = self._executor.execute(KeyAction("reload", keys=("LEFTCTRL", "R")), raw=raw, norm="reload")
            return out or DispatchResult("reload", raw, "Reload")

        if intent in ("open_web", "focus_app") and target:
            out = self._executor.execute(FocusApp(target), raw=raw, norm=f"focus {target}")
            return out or DispatchResult("focus_app", raw, f"Focused {target}")

        if intent == "next_window":
            out = self._executor.execute(WindowCycle("next"), raw=raw, norm="next window")
            return out or DispatchResult("window", raw, "next_window")

        if intent == "prev_window":
            out = self._executor.execute(WindowCycle("prev"), raw=raw, norm="previous window")
            return out or DispatchResult("window", raw, "prev_window")

        if intent in ("close_window", "minimize_window", "maximize_window"):
            kind = intent.split("_", 1)[0]
            out = self._executor.execute(WindowControl(kind), raw=raw, norm=intent.replace("_", " "))  # type: ignore[arg-type]
            return out or DispatchResult("window", raw, intent)

        if intent == "window_snap":
            direction = str(plan.get("direction") or "left").lower()
            if direction not in ("left", "right", "up", "down"):
                direction = "left"
            out = self._executor.execute(WindowSnap(direction), raw=raw, norm=f"window {direction}")  # type: ignore[arg-type]
            return out or DispatchResult("window", raw, f"snap_{direction}")

        if intent == "key_press":
            raw_key = str(plan.get("key") or target or "").strip().lower().replace(" ", "_")
            binding_name = _KEY_ALIASES.get(raw_key)
            if binding_name and binding_name in KEY_BINDINGS:
                out = self._executor.execute(KEY_BINDINGS[binding_name], raw=raw, norm=binding_name)
                if out is not None:
                    return out
            return DispatchResult("unmatched", raw, f"Unsupported key_press: {raw_key!r}")

        if intent == "media":
            act = str(plan.get("action") or plan.get("media_action") or target or "play").strip().lower().replace(" ", "_")
            dom_act, fb_key = _MEDIA_FALLBACK_KEYS.get(act, ("play", "PLAYPAUSE"))
            out = self._executor.execute(Media(dom_act, fb_key), raw=raw, norm=dom_act)
            return out or DispatchResult("media", raw, dom_act)

        if intent == "stop_browsing":
            if self.browser_runtime is not None:
                self.browser_runtime.cancel()
                return DispatchResult("browser_stop", raw, "Stopped browser agent.")
            return DispatchResult("ignored", raw, "No active browser agent to stop.")

        if intent == "browse":
            goal = str(plan.get("goal") or target or text or raw).strip()
            if self.browser_runtime is not None and goal:
                agent = getattr(self.browser_runtime, "agent", None)
                if agent is not None and getattr(agent, "is_running", False):
                    self.browser_runtime.steer(goal)
                    return DispatchResult("browser_steer", raw, f"Steered browser agent: {goal}")
                self.browser_runtime.submit_goal(goal)
                return DispatchResult("browser_agent", raw, f"Started browser goal: {goal}")
            if goal:
                out = self._executor.execute(FocusApp(goal), raw=raw, norm=f"open {goal}")
                if out is not None:
                    return out
            return DispatchResult("browser_unavailable", raw, "Browser runtime is not connected.")

        if intent == "terminal":
            instr = str(plan.get("instruction") or target or text or raw).strip()
            out = self._executor.execute(Terminal(instr), raw=raw, norm=f"terminal {instr}")
            return out or DispatchResult("terminal", raw, instr)

        if intent == "ask":
            q = str(plan.get("question") or text or raw).strip()
            out = self._executor.execute(Ask(q), raw=raw, norm=f"ask {q}")
            return out or DispatchResult("assistant", raw, q)

        return DispatchResult("ignored", raw, f"Unknown LLM intent: {intent!r}")

    def _clear_pending(self) -> None:
        if self.targeting is not None:
            self.targeting.discard_pending()
