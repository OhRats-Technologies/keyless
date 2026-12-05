"""Voice command router: browser policy, pure parsing, and command execution."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from typing import TYPE_CHECKING

import numpy as np

from keyless.input.pointer import DryRunPointerBackend, PointerBackend
from keyless.browser.bridge import BrowserBridge
from keyless.routing.browser_policy import BrowserVoicePolicy
from keyless.routing.command_splitter import execute_compound_voice_commands
from keyless.routing.continuity import FocusEvent, FocusMemory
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
    from keyless.routing.llm import LLMAgent
    from keyless.targeting import TargetingService

logger = logging.getLogger(__name__)


class VoiceCommandRouter:
    """Route transcripts between deterministic actions and prefix-routed AI workflows."""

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
        self.llm_agent = llm_agent
        self.system1 = system1
        self.dictate_unprefixed = dictate_unprefixed
        self.targeting = targeting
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
        gaze = getattr(self._executor, "gaze", None)
        self._browser_policy = (
            BrowserVoicePolicy(browser_runtime, gaze, targeting, self.firefox_bridge)
            if gaze is not None
            else None
        )
        self._focus = FocusMemory()

    def dispatch(self, transcript: str) -> DispatchResult:
        """Route an utterance, supporting one-breath compound trailing commands."""
        resume = self._focus.resolve(normalize_command(transcript))
        if resume is not None:
            result = self._resume(resume)
            if result is not None:
                self._remember(result)
                return result
        pause_s = 0.0 if self._dry_run else 0.12
        _, results = execute_compound_voice_commands(
            transcript,
            self._dispatch_single,
            pause_between_s=pause_s,
        )
        if not results:
            result = self._dispatch_single(transcript)
            self._remember(result)
            return result
        if len(results) == 1:
            self._remember(results[0])
            return results[0]
        result = DispatchResult(
            results[-1].route,
            transcript.strip(),
            " -> ".join(f"{r.route}:{r.detail}" for r in results),
            payload={"steps": [r.__dict__ for r in results]},
        )
        self._remember(result)
        return result

    def _resume(self, resume) -> DispatchResult | None:
        """Re-run the remembered action from a deictic follow-up."""
        event = resume.event
        if resume.kind == "resume":
            return self._dispatch_single(event.transcript, _from_llm=True)
        if resume.kind == "open" and (event.url or event.target):
            return self._dispatch_single(f"open {event.url or event.target}", _from_llm=True)
        if resume.kind == "click" and event.target:
            return self._dispatch_single(f"click {event.target}", _from_llm=True)
        return None

    def _remember(self, result: DispatchResult) -> None:
        payload = result.payload if isinstance(result.payload, dict) else {}
        coords = None
        if payload.get("x") is not None and payload.get("y") is not None:
            coords = (int(payload["x"]), int(payload["y"]))
        self._focus.record(FocusEvent(
            t=time.monotonic(),
            transcript=result.transcript,
            route=result.route,
            target=str(payload.get("target") or "").strip(),
            url=str(payload.get("url") or "").strip(),
            coords=coords,
            ok=result.route not in ("ignored", "empty", "unmatched", "gaze_vlm_miss"),
        ))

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
            click_grounding=self.targeting is not None,
            browser_tab_control=bool(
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
        if (
            not from_llm
            and self.system1 is not None
            and getattr(self.system1, "available", False)
        ):
            s1_res = self._dispatch_via_system1(raw)
            if s1_res is not None:
                return s1_res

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

    def _dispatch_via_system1(self, raw: str) -> DispatchResult | None:
        """Fast single-pass d1-2B chatter gate and intent router (0 output tokens)."""
        active_app = self.targeting.active_app_name() if self.targeting is not None else ""
        try:
            decision = self.system1.route_voice(raw, active_app=active_app)  # type: ignore[attr-defined]
        except Exception as exc:
            logger.debug("d1 System-1 routing failed (%s); falling back.", exc)
            return None
        if decision is None:
            return None

        base_threshold = float(getattr(self.system1, "chatter_threshold", 0.85))
        intent = str(getattr(decision, "intent", "") or "").strip().lower()
        intent_conf = float(getattr(decision, "intent_confidence", 0.0))
        target = str(getattr(decision, "target", "") or "").strip()
        is_cmd = float(getattr(decision, "is_command", 0.0))
        crisp_intents = {"key_press", "click_here", "click_target", "open_web", "focus_app", "scroll"}
        threshold = min(base_threshold, 0.78) if (intent in crisp_intents and intent_conf >= 0.80) else base_threshold

        if is_cmd < threshold or intent == "ignore":
            return DispatchResult(
                "ignored",
                raw,
                f"Ignored casual speech (p={is_cmd:.2f})",
                payload={
                    "via": "d1_system1",
                    "intent": intent or "ignore",
                    "is_command": round(is_cmd, 3),
                },
            )

        def _finish(phrase: str) -> DispatchResult:
            res = self._dispatch_single(phrase, _from_llm=True)
            payload = dict(res.payload) if isinstance(res.payload, dict) else {}
            payload.setdefault("via", "d1_system1")
            payload.setdefault("intent", intent)
            payload.setdefault("is_command", round(is_cmd, 3))
            if target:
                payload.setdefault("target", target)
            return DispatchResult(res.route, raw, res.detail, payload=payload)

        if intent == "click_target":
            return _finish(f"click {target}" if target else "click")
        if intent == "click_here":
            return _finish("click")
        if intent in ("focus_app", "open_web"):
            low_raw = raw.lower()
            cleaned_tgt = re.sub(
                r"\s+(?:(?:in|on)\s+(?:a\s+)?new\s+tab|website|web|desktop\s+app|desktop|app)$",
                "",
                target,
                flags=re.IGNORECASE,
            ).strip(" .,!?")
            if not cleaned_tgt:
                from keyless.routing.filler import strip_command_wrappers
                cleaned_tgt = re.sub(
                    r"^(?:open|launch|go\s+to|visit|switch\s+to|focus)\s+(?:the\s+)?",
                    "",
                    strip_command_wrappers(raw),
                    flags=re.IGNORECASE,
                )
                cleaned_tgt = re.sub(
                    r"\s+(?:(?:in|on)\s+(?:a\s+)?new\s+tab|website|web|desktop\s+app|desktop|app)$",
                    "",
                    cleaned_tgt,
                    flags=re.IGNORECASE,
                ).strip(" .,!?")
            if intent == "open_web":
                # Open a page; never "focus" (click) a desktop window for a web target.
                if not cleaned_tgt:
                    return _finish("open browser")
                if "new tab" in low_raw:
                    return _finish(f"open {cleaned_tgt} in a new tab")
                return _finish(f"open {cleaned_tgt}")
            if cleaned_tgt:
                if any(k in low_raw for k in ("desktop", " app")):
                    return _finish(f"focus app:{cleaned_tgt}")
                return _finish(f"focus {cleaned_tgt}")
        if intent == "tab_control":
            low = raw.lower()
            if "new" in low:
                return _finish("new tab")
            if "close" in low:
                return _finish("close tab")
            if target:
                clean_tab = re.sub(r"\s+tab$", "", target, flags=re.IGNORECASE).strip(" .,!?")
                return _finish(f"go to tab {clean_tab or target}")
        if intent == "scroll":
            low = raw.lower()
            if "top" in low:
                return _finish("scroll to top")
            if "bottom" in low:
                return _finish("scroll to bottom")
            direction = "up" if "up" in low else "left" if "left" in low else "right" if "right" in low else "down"
            return _finish(f"scroll {direction}")
        if intent == "type_text" and target:
            return _finish(f"type {target}")
        if intent == "key_press":
            for k in ("enter", "escape", "tab", "space", "backspace", "copy", "paste", "undo", "redo"):
                if k in raw.lower() or k in target.lower():
                    return _finish(k)
        if intent == "terminal":
            return _finish(f"terminal {target or raw}")
        if intent == "ask":
            return _finish(f"ask {raw}")
        return None

    def _dispatch_via_llm(self, raw: str) -> DispatchResult | None:
        """Use the configured LLM backend (with screenshot when supported) to interpret voice intent."""
        assert self.llm_agent is not None
        active_app = self.targeting.active_app_name() if self.targeting is not None else ""
        screenshot: bytes | None = None
        provider = getattr(self.llm_agent, "provider", None)
        caps = getattr(provider, "capabilities", None)
        if (
            self.targeting is not None
            and caps is not None
            and getattr(caps, "image_input", False)
            and hasattr(self.targeting, "capture_screenshot_png")
        ):
            screenshot = self.targeting.capture_screenshot_png()
        try:
            if screenshot is not None:
                plan = self.llm_agent.route_voice_intent(
                    raw, active_app=active_app, screenshot_png=screenshot
                )
            else:
                plan = self.llm_agent.route_voice_intent(raw, active_app=active_app)
        except Exception as exc:
            logger.debug("LLM intent routing failed (%s); falling back.", exc)
            return None

        intent = str(plan.get("intent") or "").strip().lower()
        target = str(plan.get("target") or "").strip()
        text = str(plan.get("text") or "").strip()

        if not intent or intent == "ignore":
            return None

        def _finish(phrase: str) -> DispatchResult:
            res = self._dispatch_single(phrase, _from_llm=True)
            payload = dict(res.payload) if isinstance(res.payload, dict) else {}
            payload.setdefault("via", "llm_vision" if screenshot is not None else "llm")
            payload.setdefault("intent", intent)
            if target:
                payload.setdefault("target", target)
            return DispatchResult(res.route, raw, res.detail, payload=payload)

        if intent == "click_target" and target:
            btn = str(plan.get("button") or "left").lower()
            prefix = "right click" if btn == "right" else "double click" if btn == "double" else "click"
            return _finish(f"{prefix} {target}")
        if intent == "click_here":
            btn = str(plan.get("button") or "left").lower()
            phrase = "right click" if btn == "right" else "double click" if btn == "double" else "click"
            return _finish(phrase)
        if intent == "switch_tab" and target:
            return _finish(f"go to tab {target}")
        if intent == "focus_app" and target:
            return _finish(f"focus {target}")
        if intent in ("next_window", "prev_window", "close_window", "minimize_window", "maximize_window"):
            phrase_map = {
                "next_window": "next window",
                "prev_window": "previous window",
                "close_window": "close window",
                "minimize_window": "minimize window",
                "maximize_window": "maximize window",
            }
            return _finish(phrase_map[intent])
        if intent == "scroll":
            direction = str(plan.get("direction") or "down").lower()
            amount = str(plan.get("amount") or "normal").lower()
            mod = " a little" if amount == "small" else " a lot" if amount == "large" else ""
            if direction in ("top", "bottom"):
                return _finish(f"scroll to {direction}")
            return _finish(f"scroll {direction}{mod}")
        if intent == "type_into" and target and text:
            return _finish(f"type {text} in {target}")
        if intent == "type_text" and text:
            return _finish(f"type {text}")
        if intent == "key_press":
            key = str(plan.get("key") or "").lower()
            if key:
                return _finish(key)
        if intent == "media":
            action = str(plan.get("action") or "").lower().replace("_", " ")
            if action:
                return _finish(action)
        if intent == "terminal":
            instr = str(plan.get("instruction") or target or text or raw).strip()
            return _finish(f"terminal {instr}")
        if intent == "ask":
            q = str(plan.get("question") or text or raw).strip()
            return _finish(f"ask {q}")
        return None

    def _clear_pending(self) -> None:
        if self.targeting is not None:
            self.targeting.discard_pending()
