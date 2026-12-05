"""Browser-runtime policy for voice transcripts.

This layer decides whether an utterance belongs to the Playwright Firefox agent
(confirmation, barge-in, gaze scrolling, deterministic reflexes, agentic goals)
and hands the side effect to the runtime. Everything else falls through to the
pure parser and executor.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from keyless.routing.commands import DispatchResult
from keyless.routing.parsing import parse_voice_scroll_command

if TYPE_CHECKING:
    from keyless.routing.gaze_tracker import GazeTracker
    from keyless.routing.gaze_clicker import GazeVLMClicker

_CONFIRM_YES = {"confirm", "yes", "approve", "do it", "go ahead", "proceed", "send it"}
_CONFIRM_NO = {"cancel", "no", "stop", "abort", "never mind", "dont", "don't"}
_BARGE_IN_STOP = {"stop", "cancel", "abort", "stop browsing", "never mind", "halt"}

_EXPLICIT_BROWSE_PREFIXES = (
    "browse ",
    "browser ",
    "playwright ",
    "search ",
    "google ",
    "look up ",
    "look for ",
    "open ",
    "go to ",
    "navigate to ",
    "watch ",
    "play ",
    "find ",
    "show me ",
    "pull up ",
    "youtube ",
    "check ",
    "weather ",
    "what is the weather ",
    "whats the weather ",
    "what's the weather ",
    "summarize ",
    "read this ",
    "what does this page ",
)

_NON_BROWSE_OPEN_PREFIXES = (
    "open app ",
    "open tab ",
    "open new tab",
    "open a new tab",
    "go to tab ",
    "go to top",
    "go to bottom",
    "go to sleep",
    "play video",
    "play the video",
)

_IN_BROWSER_DETERMINISTIC_EXCLUSIONS = {
    "click here",
    "click now",
    "click it",
    "click that",
    "select all",
    "press enter",
    "press escape",
}

_TAB_NUM_MAP = {
    "1": 0,
    "one": 0,
    "first": 0,
    "2": 1,
    "two": 1,
    "second": 1,
    "3": 2,
    "three": 2,
    "third": 2,
    "4": 3,
    "four": 3,
    "fourth": 3,
    "5": 4,
    "five": 4,
    "fifth": 4,
    "6": 5,
    "six": 5,
    "7": 6,
    "seven": 6,
    "8": 7,
    "eight": 7,
    "9": 8,
    "nine": 8,
}
_TAB_SWITCH_RE = re.compile(r"^(?:switch to\s+)?tab\s+(\w+)$", re.IGNORECASE)
_TARGETED_TYPE_RE = re.compile(r"^(?:type|write|enter)\s+.+\s+(?:in|into|on)\s+.+$")

# (phrases, fast action, argument). Order is not significant; phrases are disjoint.
_FAST_REFLEXES: tuple[tuple[tuple[str, ...], str, Any], ...] = (
    (("go back", "back", "previous page"), "go_back", None),
    (("new tab", "open new tab", "open a new tab"), "new_tab", None),
    (("close tab", "close this tab"), "close_tab", None),
    (("reload", "refresh", "reload page", "refresh page"), "reload", None),
    (("pause video", "play video", "resume video", "toggle play"), "media_key", "k"),
    (
        ("fullscreen", "full screen", "exit fullscreen", "toggle fullscreen"),
        "media_key",
        "f",
    ),
    (("mute video", "unmute video", "toggle mute"), "media_key", "m"),
    (
        (
            "theater mode",
            "theatre mode",
            "press theater mode",
            "press theatre mode",
            "enter theater mode",
            "enter theatre mode",
            "exit theater mode",
            "exit theatre mode",
            "toggle theater mode",
            "toggle theatre mode",
        ),
        "media_key",
        "t",
    ),
    (
        (
            "captions",
            "subtitles",
            "toggle captions",
            "toggle subtitles",
            "turn on captions",
            "turn off captions",
        ),
        "media_key",
        "c",
    ),
    (("miniplayer", "mini player", "toggle miniplayer"), "media_key", "i"),
    (
        (
            "split view",
            "open split view",
            "add split view",
            "enter split view",
            "split tab",
            "split tabs",
        ),
        "split_view",
        "add",
    ),
    (
        (
            "exit split view",
            "close split view",
            "separate split view",
            "unsplit",
            "unsplit tabs",
            "separate tabs",
        ),
        "split_view",
        "separate",
    ),
    (
        (
            "swap split view",
            "reverse split view",
            "flip split view",
            "swap split",
            "reverse tabs",
        ),
        "split_view",
        "reverse",
    ),
    (
        ("left pane", "focus left pane", "left split", "left tab"),
        "split_view",
        "left",
    ),
    (
        ("right pane", "focus right pane", "right split", "right tab"),
        "split_view",
        "right",
    ),
    (("switch split", "other pane", "next pane"), "split_view", "switch"),
)


class BrowserVoicePolicy:
    """Decides whether a transcript belongs to the Playwright browser runtime."""

    def __init__(
        self,
        runtime: Any | None,
        gaze: GazeTracker,
        clicker: GazeVLMClicker | None,
        firefox_bridge: Any | None = None,
    ) -> None:
        self.runtime = runtime
        self.gaze = gaze
        self.clicker = clicker
        self.firefox_bridge = firefox_bridge

    def try_handle(self, raw: str, norm: str) -> DispatchResult | None:
        runtime = self.runtime
        if runtime is None:
            return None

        cmd = raw.lower().strip(" .,!?\"'")
        if not cmd:
            return None

        if runtime.agent.awaiting_confirmation:
            if cmd in _CONFIRM_YES or norm in _CONFIRM_YES:
                runtime.confirm(True)
                return DispatchResult("browser_confirm", raw, "Confirmed browser action")
            if cmd in _CONFIRM_NO or norm in _CONFIRM_NO:
                runtime.confirm(False)
                return DispatchResult("browser_confirm", raw, "Cancelled browser action")

        if runtime.agent.is_running and (
            cmd in _BARGE_IN_STOP
            or norm in _BARGE_IN_STOP
            or norm.startswith(("stop ", "cancel ", "abort "))
        ):
            runtime.cancel()
            return DispatchResult("browser_cancel", raw, "Cancelled active browser task")

        in_browser = self._is_playwright_firefox_focused()
        if in_browser:
            self._sync_active_tab(runtime)

        scroll_cmd = parse_voice_scroll_command(norm) or parse_voice_scroll_command(raw)
        if scroll_cmd is not None and in_browser:
            gx, gy, _ = self.gaze.current_state()
            px_step = (
                240
                if scroll_cmd.amount == "small"
                else (760 if scroll_cmd.amount == "large" else 500)
            )
            if runtime.scroll_at_gaze(
                gaze_x=gx,
                gaze_y=gy,
                direction=scroll_cmd.direction,
                amount_px=px_step,
                continuous=scroll_cmd.continuous,
                win_origin=self._active_window_origin(),
            ):
                return DispatchResult(
                    "browser_scroll",
                    raw,
                    f"Playwright gaze scroll ({scroll_cmd.direction}, amount={scroll_cmd.amount}, continuous='{scroll_cmd.continuous}')",
                )

        if in_browser:
            fast = self._fast_reflex(runtime, raw, norm)
            if fast is not None:
                return fast

        if self._is_agent_goal(raw, cmd, norm, in_browser):
            runtime.submit_goal(raw)
            return DispatchResult(
                "browser_agent", raw, f"Submitted browser goal: {raw}"
            )

        return None

    def _is_playwright_firefox_focused(self) -> bool:
        if self.runtime is None or not self.runtime.session.is_running:
            return False
        if self.clicker is not None:
            return self.clicker._is_firefox_active()
        return True

    def _active_window_origin(self) -> tuple[int, int] | None:
        if self.clicker is None:
            return None
        try:
            ctx = self.clicker.detector.capturer.get_active_window_context(
                self.clicker.screen_w,
                self.clicker.screen_h,
                desktop_atspi=self.clicker.desktop_atspi,
            )
            if ctx.rect is not None:
                return (int(ctx.rect[0]), int(ctx.rect[1]))
        except Exception:
            pass
        return None

    def _sync_active_tab(self, runtime: Any) -> None:
        bridge = self.firefox_bridge
        if (
            bridge is not None
            and bridge.is_connected
            and hasattr(bridge, "get_active_tab")
            and hasattr(runtime.session, "active_tab_url")
        ):
            try:
                tab = bridge.get_active_tab()
                if tab is not None:
                    runtime.session.active_tab_url = tab.url
                    runtime.session.active_tab_title = tab.title
            except Exception:
                pass
        if hasattr(runtime.session, "active_window_title"):
            try:
                atspi = self.clicker.desktop_atspi if self.clicker is not None else None
                if atspi is not None and atspi.available:
                    _, win_title = atspi.get_active_window_info()
                    runtime.session.active_window_title = str(win_title or "")
            except Exception:
                pass

    def _fast_reflex(
        self, runtime: Any, raw: str, norm: str
    ) -> DispatchResult | None:
        for phrases, action, arg in _FAST_REFLEXES:
            if norm in phrases:
                if runtime.run_fast_action(action, arg):
                    suffix = f":{arg}" if arg is not None else ""
                    return DispatchResult("browser_fast", raw, f"{action}{suffix}")

        m_tab = _TAB_SWITCH_RE.match(norm)
        if m_tab and m_tab.group(1) in _TAB_NUM_MAP:
            tab_idx = _TAB_NUM_MAP[m_tab.group(1)]
            if runtime.run_fast_action("switch_tab", tab_idx):
                return DispatchResult("browser_fast", raw, f"switch_tab:{tab_idx}")
        return None

    def _is_agent_goal(self, raw: str, cmd: str, norm: str, in_browser: bool) -> bool:
        is_explicit_browse = (
            norm.startswith(_EXPLICIT_BROWSE_PREFIXES)
            or cmd.startswith(_EXPLICIT_BROWSE_PREFIXES)
        ) and not cmd.startswith(_NON_BROWSE_OPEN_PREFIXES) and not norm.startswith(
            _NON_BROWSE_OPEN_PREFIXES
        )
        if is_explicit_browse:
            return True
        if not in_browser or norm in _IN_BROWSER_DETERMINISTIC_EXCLUSIONS:
            return False
        return bool(_TARGETED_TYPE_RE.match(norm)) or norm.startswith(
            ("click ", "select ", "fill ", "ask ", "press ", "check ", "uncheck ", "choose ", "pick ")
        ) or cmd.startswith(
            ("click ", "select ", "fill ", "ask ", "press ", "check ", "uncheck ", "choose ", "pick ")
        )
