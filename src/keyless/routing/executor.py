"""Executor: the only place where routed commands touch the outside world.

``CommandExecutor.execute`` returns ``None`` when a command parsed but could not
be carried out, which lets the router fall through to its generic fallbacks.
Clicks and gaze anchoring are delegated to ``gaze_actions``.
"""

from __future__ import annotations

import re
import subprocess
import sys
import time
from urllib.parse import quote_plus
from collections.abc import Callable
from typing import TYPE_CHECKING, Protocol

from keyless.input.pointer import DryRunPointerBackend, PointerBackend
from keyless.browser.bridge import BrowserBridge
from keyless.routing.commands import (
    KEY_BINDINGS,
    AmbiguousSwitch,
    Ask,
    BrowserInstruction,
    ClickIntent,
    Command,
    DictateText,
    DispatchResult,
    Empty,
    FocusApp,
    GazeClick,
    KeyAction,
    Media,
    NewTab,
    SaveIcon,
    Scroll,
    SwitchTab,
    SyncWindow,
    Terminal,
    TypeText,
    Unmatched,
    WindowControl,
    WindowCycle,
    WindowSnap,
)
from keyless.routing.gaze_actions import GazeActionExecutor
from keyless.routing.gaze_tracker import GazeTracker
from keyless.routing.screen_vocab import extract_screen_terms, repair_text_with_vocab

if TYPE_CHECKING:
    import numpy as np

    from keyless.routing.llm import LLMAgent
    from keyless.targeting import TargetingService

ORDINAL_KEYS = {
    "1": "1",
    "first": "1",
    "one": "1",
    "2": "2",
    "second": "2",
    "two": "2",
    "3": "3",
    "third": "3",
    "three": "3",
    "4": "4",
    "fourth": "4",
    "four": "4",
    "5": "5",
    "fifth": "5",
    "five": "5",
    "6": "6",
    "sixth": "6",
    "six": "6",
    "7": "7",
    "seventh": "7",
    "seven": "7",
    "8": "8",
    "eighth": "8",
    "eight": "8",
}

_APP_SEARCH_ALIASES = {
    "vscode": "visual studio code",
    "vs code": "visual studio code",
    "code": "visual studio code",
    "chrome": "google chrome",
}

_WEB_SHORTCUTS = {
    "youtube": "https://www.youtube.com",
    "youtube music": "https://music.youtube.com",
    "gmail": "https://mail.google.com",
    "mail": "https://mail.google.com",
    "google": "https://www.google.com",
    "github": "https://github.com",
    "reddit": "https://www.reddit.com",
    "x": "https://x.com",
    "twitter": "https://x.com",
    "gemini": "https://gemini.google.com",
    "chatgpt": "https://chatgpt.com",
    "claude": "https://claude.ai",
    "notion": "https://www.notion.so",
    "figma": "https://www.figma.com",
    "linear": "https://linear.app",
    "netflix": "https://www.netflix.com",
    "wikipedia": "https://en.wikipedia.org",
    "hacker news": "https://news.ycombinator.com",
    "amazon": "https://www.amazon.com",
    "linkedin": "https://www.linkedin.com",
    "twitch": "https://www.twitch.tv",
    "google calendar": "https://calendar.google.com",
    "google docs": "https://docs.google.com",
    "google drive": "https://drive.google.com",
    "google maps": "https://maps.google.com",
}

_DOMAIN_RE = re.compile(
    r"^(?:https?://)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|org|net|io|ai|dev|app|co|gg|tv|me|edu|gov|ca|uk|de|fr|jp|xyz|sh|so|cloud|tech|news|info|page|site|online|store|live|fm|to|ly|ch|nl|eu)(?:/[^\s]*)?$",
    re.IGNORECASE,
)


def _resolve_web_url(target: str) -> str | None:
    clean = target.strip()
    if not clean:
        return None
    low = clean.lower()
    if low.startswith("search:youtube:"):
        q = clean[len("search:youtube:") :].strip()
        return f"https://www.youtube.com/results?search_query={quote_plus(q)}" if q else None
    if low.startswith("search:google:"):
        q = clean[len("search:google:") :].strip()
        return f"https://www.google.com/search?q={quote_plus(q)}" if q else None
    if low in _WEB_SHORTCUTS:
        return _WEB_SHORTCUTS[low]
    if low.startswith(("http://", "https://")):
        return clean
    if _DOMAIN_RE.match(clean):
        return f"https://{clean}"
    return None


class CommandExecutor(Protocol):
    """Side-effect boundary for typed commands."""

    def execute(
        self, command: Command, *, raw: str, norm: str
    ) -> DispatchResult | None: ...


class SideEffectExecutor:
    """Concrete executor bound to the pointer, bridges, targeting and LLM agent."""

    def __init__(
        self,
        pointer: PointerBackend,
        *,
        llm_agent: LLMAgent | None = None,
        targeting: TargetingService | None = None,
        gaze_provider: Callable[[], tuple[float, float] | None] | None = None,
        gaze_state_provider: Callable[
            [], tuple[float, float, np.ndarray | None] | None
        ]
        | None = None,
        on_before_click: Callable[[int, int], None] | None = None,
        firefox_bridge: BrowserBridge | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.pointer = pointer
        self.llm_agent = llm_agent
        self.targeting = targeting
        self.firefox_bridge = (
            firefox_bridge
            if firefox_bridge is not None
            else (targeting.dom_bridge if targeting is not None else None)
        )
        self.desktop_atspi = targeting.desktop_atspi if targeting is not None else None
        fallback_xy = (
            (targeting.screen_w * 0.5, targeting.screen_h * 0.5)
            if targeting is not None
            else (960.0, 540.0)
        )
        self.gaze = GazeTracker(
            gaze_provider, gaze_state_provider, fallback_xy
        )
        self._gaze_actions = GazeActionExecutor(
            pointer,
            gaze=self.gaze,
            targeting=targeting,
            firefox_bridge=self.firefox_bridge,
            desktop_atspi=self.desktop_atspi,
            on_before_click=on_before_click,
        )
        self._clock = clock
        self._window_cycle_step = 0
        self._window_cycle_last_t = 0.0

    def execute(
        self, command: Command, *, raw: str, norm: str
    ) -> DispatchResult | None:
        if isinstance(command, (Empty, Unmatched)):
            return None

        if not isinstance(command, (GazeClick, Media)):
            self._reset_window_cycle_if_needed(norm)

        if isinstance(command, GazeClick):
            return self._gaze_actions.click(command, raw)
        if isinstance(command, Media):
            return self._media(command, raw)
        if isinstance(command, SyncWindow):
            return self._gaze_actions.sync_window(raw)
        if isinstance(command, WindowControl):
            return self._window_control(command, raw)
        if isinstance(command, WindowSnap):
            return self._window_snap(command, raw)
        if isinstance(command, WindowCycle):
            return self._window_cycle(command, raw)
        if isinstance(command, FocusApp):
            return self._focus_app(command, raw)
        if isinstance(command, SwitchTab):
            return self._switch_tab(command, raw)
        if isinstance(command, AmbiguousSwitch):
            return self._ambiguous_switch(command, raw)
        if isinstance(command, NewTab):
            return self._new_tab(command, raw)
        if isinstance(command, SaveIcon):
            return self._gaze_actions.save_icon(command, raw)
        if isinstance(command, Scroll):
            return self._scroll(command, raw, norm)
        if isinstance(command, KeyAction):
            return self._key_action(command, raw)
        if isinstance(command, ClickIntent):
            return self._gaze_actions.click_intent(command, raw)
        if isinstance(command, TypeText):
            repaired = self._repair_with_screen_vocab(command.text)
            self.pointer.type_text(repaired)
            return DispatchResult(
                "type",
                raw,
                f"Typed {len(repaired)} chars",
                payload={"text": repaired},
            )
        if isinstance(command, Terminal):
            return self._terminal(command, raw)
        if isinstance(command, Ask):
            return self._ask(command, raw)
        if isinstance(command, BrowserInstruction):
            return self._browser_instruction(command, raw)
        if isinstance(command, DictateText):
            repaired = self._repair_with_screen_vocab(command.text)
            self.pointer.type_text(repaired)
            return DispatchResult(
                "type_fallback", raw, f"Dictated {len(repaired.rstrip())} chars"
            )
        return None

    def _repair_with_screen_vocab(self, text: str) -> str:
        """Apply Hex-style on-screen AX vocabulary repair to dictated text."""
        if not text or self.desktop_atspi is None or not getattr(self.desktop_atspi, "available", False):
            return text
        try:
            labels: list[str] = []
            if hasattr(self.desktop_atspi, "get_active_window_info"):
                app_name, win_title = self.desktop_atspi.get_active_window_info()  # type: ignore[attr-defined]
                if app_name:
                    labels.append(str(app_name))
                if win_title:
                    labels.append(str(win_title))
            nodes = self.desktop_atspi.scan_active_window(max_nodes=80, max_depth=14, budget_ms=35.0)  # type: ignore[attr-defined]
            for n in nodes:
                name = getattr(n, "name", "")
                if name:
                    labels.append(str(name))
            vocab = extract_screen_terms(labels)
            return repair_text_with_vocab(text, vocab) if vocab else text
        except Exception:
            return text

    def _reset_window_cycle_if_needed(self, norm: str) -> None:
        if not norm.endswith("window") and norm not in ("switch tab", "switch app"):
            self._window_cycle_step = 0

    def _media(self, command: Media, raw: str) -> DispatchResult:
        if self.targeting is not None:
            self.targeting.discard_pending()
        if self.firefox_bridge is not None and self.firefox_bridge.is_connected:
            if self.firefox_bridge.execute_media_action(command.dom_action):
                return DispatchResult(
                    "media_dom", raw, f"Firefox DOM media: {command.dom_action}"
                )
        self.pointer.key_combo(command.fallback_key)
        return DispatchResult("deterministic", raw, f"media_key:{command.dom_action}")

    def _window_control(self, command: WindowControl, raw: str) -> DispatchResult:
        if sys.platform == "darwin":
            if command.kind == "close":
                self.pointer.key_combo("LEFTMETA", "LEFTSHIFT", "W")
            elif command.kind == "minimize":
                self.pointer.key_combo("LEFTMETA", "M")
            else:
                self.pointer.key_combo("LEFTCTRL", "LEFTMETA", "F")
        else:
            if command.kind == "close":
                self.pointer.key_combo("LEFTALT", "F4")
            elif command.kind == "minimize":
                self.pointer.key_combo("LEFTMETA", "H")
            else:
                self.pointer.key_combo("LEFTALT", "F10")
        return DispatchResult("deterministic", raw, f"{command.kind}_window")

    def _window_snap(self, command: WindowSnap, raw: str) -> DispatchResult:
        key_map = {"left": "LEFT", "right": "RIGHT", "up": "UP", "down": "DOWN"}
        self.pointer.key_combo("LEFTMETA", key_map[command.direction])
        return DispatchResult("deterministic", raw, f"window_snap_{command.direction}")

    def _window_cycle(self, command: WindowCycle, raw: str) -> DispatchResult:
        if command.direction == "next":
            self._cycle_next_window()
            return DispatchResult("deterministic", raw, "os_window_next")
        self._cycle_prev_window()
        return DispatchResult("deterministic", raw, "os_window_prev")

    def _cycle_next_window(self) -> None:
        """Step through open windows via Alt+Tab, incrementing within an 8s burst."""
        now = self._clock()
        if now - self._window_cycle_last_t <= 8.0 and self._window_cycle_step > 0:
            self._window_cycle_step = (self._window_cycle_step % 8) + 1
        else:
            self._window_cycle_step = 1
        self._window_cycle_last_t = now
        mod = "LEFTMETA" if sys.platform == "darwin" else "LEFTALT"
        if hasattr(self.pointer, "hold_and_tap"):
            self.pointer.hold_and_tap(mod, "TAB", count=self._window_cycle_step)
        else:
            self.pointer.key_combo(mod, "TAB")

    def _cycle_prev_window(self) -> None:
        self._window_cycle_step = 0
        mod = "LEFTMETA" if sys.platform == "darwin" else "LEFTALT"
        self.pointer.key_combo(mod, "LEFTSHIFT", "TAB")

    def _open_url(self, url: str) -> bool:
        if isinstance(self.pointer, DryRunPointerBackend):
            return True
        cmd = ["/usr/bin/open", url] if sys.platform == "darwin" else ["xdg-open", url]
        try:
            res = subprocess.run(cmd, capture_output=True, timeout=4.0, check=False)
            return res.returncode == 0
        except Exception:
            return False

    def _focus_app(self, command: FocusApp, raw: str) -> DispatchResult:
        raw_target = command.target.strip()
        force_web = raw_target.lower().startswith("web:")
        force_app = raw_target.lower().startswith("app:")
        target = raw_target[4:].strip() if (force_web or force_app) else raw_target

        # 1. Explicit web request, explicit URL/domain, or web search
        explicit_url = (
            force_web
            or target.lower().startswith(("http://", "https://", "search:"))
            or bool(_DOMAIN_RE.match(target))
        )
        if explicit_url:
            url = _resolve_web_url(target)
            if url is not None:
                if self._open_url(url):
                    return DispatchResult(
                        "open_url",
                        raw,
                        f"Opened {url}",
                        payload={"url": url, "target": target, "action": "open_url"},
                    )
                return DispatchResult(
                    "os_window_miss",
                    raw,
                    f"Could not open {url}",
                    payload={"url": url, "target": target},
                )

        # 2. Installed/running desktop app (handles Claude.app, ChatGPT.app, WhatsApp.app, etc.)
        if self._focus_os_app_via_overview(target):
            return DispatchResult(
                "os_window_switch",
                raw,
                f"Focused {target}",
                payload={"target": target},
            )

        # 3. Known web shortcut fallback (e.g. YouTube, GitHub, Gmail when no desktop app exists)
        if not force_app:
            url = _resolve_web_url(target)
            if url is not None:
                if self._open_url(url):
                    return DispatchResult(
                        "open_url",
                        raw,
                        f"Opened {url}",
                        payload={"url": url, "target": target, "action": "open_url"},
                    )
                return DispatchResult(
                    "os_window_miss",
                    raw,
                    f"Could not open {url}",
                    payload={"url": url, "target": target},
                )

            # 4. If a browser is focused, try matching an open browser tab (e.g. "Open Hatzner.")
            if self.targeting is not None and self.targeting.is_browser_focused():
                tab_res = self._gaze_actions.click_tab_text(target)
                if tab_res is not None and tab_res.route == "gaze_vlm_click":
                    return tab_res

        if sys.platform == "darwin":
            return DispatchResult(
                "os_window_miss",
                raw,
                f"App not found: {target}",
                payload={"target": target},
            )
        return DispatchResult(
            "os_window_switch",
            raw,
            f"Focused {target}",
            payload={"target": target},
        )

    def _focus_os_app_via_overview(self, app_name: str) -> bool:
        """Focus a matching window via AX/AT-SPI, then fall back to Linux overview."""
        resolved = _APP_SEARCH_ALIASES.get(app_name.strip().lower(), app_name.strip())
        if self.desktop_atspi is not None and getattr(self.desktop_atspi, "available", False):
            try:
                if self.desktop_atspi.focus_window(resolved):  # type: ignore[attr-defined]
                    return True
            except Exception:
                pass

        if sys.platform == "darwin":
            return False

        query = _APP_SEARCH_ALIASES.get(app_name.strip().lower(), app_name.strip())
        self.pointer.key_combo("LEFTMETA")
        if not isinstance(self.pointer, DryRunPointerBackend):
            time.sleep(0.18)
        self.pointer.type_text(query)
        if not isinstance(self.pointer, DryRunPointerBackend):
            time.sleep(0.15)
        self.pointer.key_combo("ENTER")
        return False

    def _switch_tab(self, command: SwitchTab, raw: str) -> DispatchResult:
        if self.firefox_bridge is not None and self.firefox_bridge.is_connected:
            title = self.firefox_bridge.switch_tab(command.target)
            if title is not None:
                return DispatchResult("tab_switch", raw, f"Firefox tab: {title}")
        if command.target in ORDINAL_KEYS:
            self.pointer.key_combo("LEFTALT", ORDINAL_KEYS[command.target])
            return DispatchResult(
                "deterministic", raw, f"tab_ordinal:{command.target}"
            )
        if self.targeting is not None:
            vlm_tab = self._gaze_actions.click_tab_text(command.target)
            if vlm_tab is not None and vlm_tab.route == "gaze_vlm_click":
                return vlm_tab
        return DispatchResult(
            "tab_miss", raw, f"No matching browser tab: {command.target}"
        )

    def _ambiguous_switch(self, command: AmbiguousSwitch, raw: str) -> DispatchResult:
        target = command.target
        if target in ("next", "next tab"):
            self.pointer.key_combo("LEFTCTRL", "TAB")
            return DispatchResult("deterministic", raw, "next_tab")
        if target in ("prev", "previous", "previous tab"):
            self.pointer.key_combo("LEFTCTRL", "LEFTSHIFT", "TAB")
            return DispatchResult("deterministic", raw, "prev_tab")
        if (
            target
            and self.firefox_bridge is not None
            and self.firefox_bridge.is_connected
        ):
            title = self.firefox_bridge.switch_tab(target)
            if title is not None:
                return DispatchResult("tab_switch", raw, f"Firefox tab: {title}")
        if target and command.wants_tab and self.targeting is not None:
            vlm_tab = self._gaze_actions.click_tab_text(target)
            if vlm_tab is not None and vlm_tab.route == "gaze_vlm_click":
                return vlm_tab
        self._focus_os_app_via_overview(target)
        return DispatchResult("os_window_switch", raw, f"OS switch/focus: {target}")

    def _new_tab(self, command: NewTab, raw: str) -> DispatchResult | None:
        if (
            command.query is not None
            and self.firefox_bridge is not None
            and self.firefox_bridge.is_connected
        ):
            if self.firefox_bridge.new_tab(command.query):
                return DispatchResult(
                    "tab_new", raw, f"Firefox new tab ({command.query})"
                )
        if command.query is None:
            self.pointer.key_combo(*self._platform_keys(("LEFTCTRL", "T")))
            return DispatchResult("deterministic", raw, "new_tab")
        return None

    def _scroll(self, command: Scroll, raw: str, norm: str) -> DispatchResult:
        if self.targeting is not None:
            self.targeting.discard_pending()
        scroll_cmd = command.command
        gx, gy, _ = self.gaze.current_state()
        firefox_active = (
            self.targeting.is_browser_focused()
            if self.targeting is not None
            else True
        )
        if (
            firefox_active
            and self.firefox_bridge is not None
            and self.firefox_bridge.is_connected
            and hasattr(self.firefox_bridge, "scroll_page")
        ):
            if self.firefox_bridge.scroll_page(
                gaze_x=gx,
                gaze_y=gy,
                direction=scroll_cmd.direction,
                amount=scroll_cmd.amount,
                continuous=scroll_cmd.continuous,
            ):
                return DispatchResult(
                    "scroll_dom",
                    raw,
                    f"Firefox DOM scroll ({scroll_cmd.direction}, amount={scroll_cmd.amount}, continuous='{scroll_cmd.continuous}')",
                )
        if norm in KEY_BINDINGS and not self.gaze.has_live_gaze:
            return self._key_action(KEY_BINDINGS[norm], raw)
        if scroll_cmd.wheel_ticks != 0:
            if self.gaze.has_live_gaze:
                self.pointer.move_absolute(int(gx), int(gy))
            if scroll_cmd.direction in ("left", "right"):
                self.pointer.scroll(dx=scroll_cmd.wheel_ticks, dy=0)
            elif scroll_cmd.direction in ("top", "bottom"):
                # Send a fast burst of large wheel ticks so long pages and
                # scrollable sidebars actually reach the very top/bottom under
                # the pointer without needing keyboard focus off an input box.
                burst = 10
                step_dy = 80 if scroll_cmd.direction == "top" else -80
                for idx in range(burst):
                    self.pointer.scroll(dx=0, dy=step_dy)
                    if idx + 1 < burst and not isinstance(self.pointer, DryRunPointerBackend):
                        time.sleep(0.008)
            else:
                self.pointer.scroll(dx=0, dy=scroll_cmd.wheel_ticks)
        return DispatchResult(
            "scroll",
            raw,
            f"scroll:{scroll_cmd.direction}:{scroll_cmd.amount}:{scroll_cmd.continuous}",
        )

    @staticmethod
    def _platform_keys(keys: tuple[str, ...]) -> tuple[str, ...]:
        """Translate standard Linux shortcuts into native macOS Command chords."""
        if sys.platform != "darwin" or not keys:
            return keys
        # Browser/editor navigation
        if keys == ("LEFTALT", "LEFT"):
            return ("LEFTMETA", "LEFTBRACE")
        if keys == ("LEFTALT", "RIGHT"):
            return ("LEFTMETA", "RIGHTBRACE")
        if keys in (("LEFTALT", "TAB"), ("LEFTALT", "LEFTSHIFT", "TAB"), ("LEFTALT", "GRAVE")):
            return ("LEFTMETA", *keys[1:])
        # Keep Ctrl+Tab / Ctrl+Shift+Tab as Control on macOS; map Ctrl+<letter> to Cmd+<letter>
        if keys[0] == "LEFTCTRL" and keys[-1] != "TAB" and "LEFTALT" not in keys:
            return ("LEFTMETA", *keys[1:])
        return keys

    def _key_action(self, command: KeyAction, raw: str) -> DispatchResult:
        if self.targeting is not None:
            self.targeting.discard_pending()
        if command.kind == "scroll":
            dy = -4 if "SCROLL_DOWN" in command.keys else 4
            self.pointer.scroll(dy=dy)
        elif command.kind == "cycle_next":
            self._cycle_next_window()
        elif command.kind == "cycle_prev":
            self._cycle_prev_window()
        elif command.kind == "delete_line":
            if sys.platform == "darwin":
                self.pointer.key_combo("LEFTMETA", "BACKSPACE")
            else:
                self.pointer.key_combo("HOME")
                self.pointer.key_combo("LEFTSHIFT", "END")
                self.pointer.key_combo("BACKSPACE")
        else:
            self.pointer.key_combo(*self._platform_keys(command.keys))
        return DispatchResult("deterministic", raw, command.detail)

    def _terminal(self, command: Terminal, raw: str) -> DispatchResult:
        if self.llm_agent is None:
            return DispatchResult(
                "error", raw, "No LLMAgent configured for Terminal route."
            )
        cmd = self.llm_agent.generate_shell_command(command.instruction)
        self.pointer.type_text(cmd)
        return DispatchResult("terminal", raw, cmd, payload={"command": cmd})

    def _ask(self, command: Ask, raw: str) -> DispatchResult:
        if self.llm_agent is None:
            return DispatchResult(
                "assistant_unavailable",
                raw,
                "No AI assistant provider is configured.",
                payload={"spoken": True},
            )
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
        if screenshot is not None:
            reply = self.llm_agent.answer_question(
                command.question, screenshot_png=screenshot
            )
        else:
            reply = self.llm_agent.answer_question(command.question)
        return DispatchResult(
            "assistant",
            raw,
            reply,
            payload={
                "reply": reply,
                "spoken": True,
                "via": "llm_vision" if screenshot is not None else "llm",
            },
        )

    def _browser_instruction(
        self, command: BrowserInstruction, raw: str
    ) -> DispatchResult:
        gaze_xy = self.gaze.current_xy()
        payload = {
            "type": "browser_command",
            "instruction": command.instruction,
            "gaze": {"x": gaze_xy[0], "y": gaze_xy[1]} if gaze_xy else None,
        }
        return DispatchResult("browser", raw, command.instruction, payload=payload)
