"""Voice command router: browser policy, pure parsing, and command execution."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

import numpy as np

from keyless.input.pointer import DryRunPointerBackend, PointerBackend
from keyless.ipc.firefox_bridge import FirefoxDOMBridge
from keyless.routing.browser_policy import BrowserVoicePolicy
from keyless.routing.command_splitter import execute_compound_voice_commands
from keyless.routing.commands import (
    DictateText,
    DispatchResult,
    Empty,
    Unmatched,
)
from keyless.routing.executor import CommandExecutor, SideEffectExecutor
from keyless.routing.parsing import normalize_command, parse_command

if TYPE_CHECKING:
    from keyless.browser.runtime import BrowserRuntime
    from keyless.routing.gaze_clicker import GazeVLMClicker
    from keyless.routing.llm import LLMAgent

logger = logging.getLogger(__name__)


class VoiceCommandRouter:
    """Route transcripts between deterministic actions and prefix-routed AI workflows."""

    def __init__(
        self,
        pointer: PointerBackend,
        llm_agent: LLMAgent | None = None,
        gaze_provider: Callable[[], tuple[float, float] | None] | None = None,
        dictate_unprefixed: bool = False,
        gaze_vlm_clicker: GazeVLMClicker | None = None,
        gaze_state_provider: Callable[
            [], tuple[float, float, np.ndarray | None] | None
        ]
        | None = None,
        on_before_click: Callable[[int, int], None] | None = None,
        firefox_bridge: FirefoxDOMBridge | None = None,
        browser_runtime: BrowserRuntime | None = None,
        executor: CommandExecutor | None = None,
    ) -> None:
        self.llm_agent = llm_agent
        self.dictate_unprefixed = dictate_unprefixed
        self.gaze_vlm_clicker = gaze_vlm_clicker
        self._dry_run = isinstance(pointer, DryRunPointerBackend)
        self.firefox_bridge = (
            firefox_bridge
            if firefox_bridge is not None
            else (
                gaze_vlm_clicker.firefox_bridge
                if gaze_vlm_clicker is not None
                else None
            )
        )
        self._executor: CommandExecutor = executor or SideEffectExecutor(
            pointer,
            llm_agent=llm_agent,
            gaze_vlm_clicker=gaze_vlm_clicker,
            gaze_provider=gaze_provider,
            gaze_state_provider=gaze_state_provider,
            on_before_click=on_before_click,
            firefox_bridge=self.firefox_bridge,
        )
        gaze = getattr(self._executor, "gaze", None)
        self._browser_policy = (
            BrowserVoicePolicy(browser_runtime, gaze, gaze_vlm_clicker, self.firefox_bridge)
            if gaze is not None
            else None
        )

    def dispatch(self, transcript: str) -> DispatchResult:
        """Route an utterance, supporting one-breath compound trailing commands."""
        pause_s = 0.0 if self._dry_run else 0.12
        _, results = execute_compound_voice_commands(
            transcript,
            self._dispatch_single,
            pause_between_s=pause_s,
        )
        if not results:
            return self._dispatch_single(transcript)
        if len(results) == 1:
            return results[0]
        return DispatchResult(
            results[-1].route,
            transcript.strip(),
            " -> ".join(f"{r.route}:{r.detail}" for r in results),
            payload={"steps": [r.__dict__ for r in results]},
        )

    def _dispatch_single(
        self, transcript: str, *, _from_llm: bool = False
    ) -> DispatchResult:
        raw = transcript.strip()
        if not raw:
            self._clear_pending()
            return DispatchResult("empty", raw, "Ignored empty transcript.")

        norm = normalize_command(raw)

        if self._browser_policy is not None:
            browser_res = self._browser_policy.try_handle(raw, norm)
            if browser_res is not None:
                self._clear_pending()
                return browser_res

        command = parse_command(
            raw,
            click_grounding=self.gaze_vlm_clicker is not None,
            firefox_tab_control=bool(
                self.firefox_bridge is not None and self.firefox_bridge.is_connected
            ),
        )
        if not isinstance(command, (Empty, Unmatched)):
            result = self._executor.execute(command, raw=raw, norm=norm)
            if result is not None:
                self._clear_pending()
                return result

        self._clear_pending()
        return self._fallback(raw, norm, from_llm=_from_llm)

    def _fallback(self, raw: str, norm: str, *, from_llm: bool) -> DispatchResult:
        if not from_llm and self.llm_agent is not None:
            llm_res = self._dispatch_via_llm(raw)
            if llm_res is not None:
                return llm_res

        if self.dictate_unprefixed:
            result = self._executor.execute(
                DictateText(raw + " "), raw=raw, norm=norm
            )
            if result is not None:
                return result

        return DispatchResult(
            "unmatched",
            raw,
            "No prefix matched (say 'Type ...', 'Terminal ...', 'Browser ...', or a command).",
        )

    def _dispatch_via_llm(self, raw: str) -> DispatchResult | None:
        """Use the configured LLM backend to interpret natural-language voice intent."""
        assert self.llm_agent is not None
        active_app = ""
        if self.gaze_vlm_clicker is not None and self.gaze_vlm_clicker.desktop_atspi is not None:
            try:
                app_name, _ = self.gaze_vlm_clicker.desktop_atspi.get_active_window_info()
                active_app = str(app_name or "")
            except Exception:
                pass
        try:
            plan = self.llm_agent.route_voice_intent(raw, active_app=active_app)
        except Exception as exc:
            logger.debug("LLM intent routing failed (%s); falling back.", exc)
            return None

        intent = str(plan.get("intent") or "").strip().lower()
        target = str(plan.get("target") or "").strip()
        text = str(plan.get("text") or "").strip()

        if not intent or intent == "ignore":
            return None
        if intent == "click_target" and target:
            btn = str(plan.get("button") or "left").lower()
            prefix = "right click" if btn == "right" else "double click" if btn == "double" else "click"
            return self._dispatch_single(f"{prefix} {target}", _from_llm=True)
        if intent == "click_here":
            btn = str(plan.get("button") or "left").lower()
            phrase = "right click" if btn == "right" else "double click" if btn == "double" else "click"
            return self._dispatch_single(phrase, _from_llm=True)
        if intent == "switch_tab" and target:
            return self._dispatch_single(f"go to tab {target}", _from_llm=True)
        if intent == "focus_app" and target:
            return self._dispatch_single(f"focus {target}", _from_llm=True)
        if intent in ("next_window", "prev_window", "close_window", "minimize_window", "maximize_window"):
            phrase_map = {
                "next_window": "next window",
                "prev_window": "previous window",
                "close_window": "close window",
                "minimize_window": "minimize window",
                "maximize_window": "maximize window",
            }
            return self._dispatch_single(phrase_map[intent], _from_llm=True)
        if intent == "scroll":
            direction = str(plan.get("direction") or "down").lower()
            amount = str(plan.get("amount") or "normal").lower()
            mod = " a little" if amount == "small" else " a lot" if amount == "large" else ""
            if direction in ("top", "bottom"):
                return self._dispatch_single(f"scroll to {direction}", _from_llm=True)
            return self._dispatch_single(f"scroll {direction}{mod}", _from_llm=True)
        if intent == "type_into" and target and text:
            return self._dispatch_single(f"type {text} in {target}", _from_llm=True)
        if intent == "type_text" and text:
            return self._dispatch_single(f"type {text}", _from_llm=True)
        if intent == "key_press":
            key = str(plan.get("key") or "").lower()
            if key:
                return self._dispatch_single(key, _from_llm=True)
        if intent == "media":
            action = str(plan.get("action") or "").lower().replace("_", " ")
            if action:
                return self._dispatch_single(action, _from_llm=True)
        if intent == "terminal":
            instr = str(plan.get("instruction") or target or text or raw).strip()
            return self._dispatch_single(f"terminal {instr}", _from_llm=True)
        if intent == "ask":
            q = str(plan.get("question") or text or raw).strip()
            return self._dispatch_single(f"ask {q}", _from_llm=True)
        return None

    def _clear_pending(self) -> None:
        if self.gaze_vlm_clicker is not None:
            self.gaze_vlm_clicker.clear_pending_snapshot()
