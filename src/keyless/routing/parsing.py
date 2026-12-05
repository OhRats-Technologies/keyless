"""Pure transcript parsing into the typed command union.

Nothing here performs I/O, touches the pointer, or reads runtime state. The only
input is the transcript text plus whether click grounding is available, which
decides whether a targeted click can consume the utterance.
"""

from __future__ import annotations

import re
from typing import cast

from keyless.routing.filler import strip_command_wrappers, strip_hesitations
from keyless.routing.commands import (
    GAZE_CLICK_WORDS,
    KEY_BINDINGS,
    MEDIA_BINDINGS,
    AmbiguousSwitch,
    Ask,
    BrowserInstruction,
    ClickAction,
    ClickIntent,
    Command,
    Empty,
    FocusApp,
    GazeClick,
    KeyAction,
    Media,
    NewTab,
    SaveIcon,
    Scroll,
    ScrollAmount,
    ScrollCommand,
    ScrollDirection,
    SwitchTab,
    SyncWindow,
    Terminal,
    TypeText,
    Unmatched,
    WindowControl,
    WindowCycle,
    WindowDirection,
    WindowSnap,
)

_SPOKEN_AFFIXES = (
    r"^(?:(?:uh|um|mm|hmm|yeah|okay|ok|hey|so|alright|please|can you|could you)\s+)+"
)

_NEW_TAB_RE = re.compile(
    r"^(?:(?:open|create)\s+(?:a\s+)?)?new\s+tab(?:\s+(?:(?:to|for|with|on)\s+)?(.+))?$",
    re.IGNORECASE,
)
_SNAP_RE = re.compile(
    r"^(?:(?:move|snap|tile|split)\s+(?:(?:this|the)\s+)?(?:window\s+)?(?:to\s+)?(?:the\s+)?|window\s+)"
    r"(left|right|up|down)$",
)
_WINDOW_FILLER_RE = re.compile(
    r"^(?:(?:uh|um|and|a|an|the|to|go\s+to|switch\s+to|move\s+to)\s+)+"
)
_OS_APP_RE = re.compile(
    r"^(?:switch\s+(?:window|app)\s+(?:to\s+)?|focus\s+(?:window\s+|app\s+|on\s+)?|open\s+app\s+)(.+)$"
)
_APP_SUFFIX_RE = re.compile(r"^(?:the\s+)?(.+?)\s+(?:window|app)$")
_BROWSER_TAB_RE = re.compile(
    r"^(?:(?:switch\s+browser\s+tab\s+(?:to\s+)?|go\s+to\s+tab\s+|open\s+tab\s+|tab\s+)(.+)|(?:open|switch\s+to|go\s+to)\s+(?:the\s+)?(.+?)\s+tab)$"
)
_ORDINAL_TAB_RE = re.compile(
    r"^(?:first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|last)\s+tab$"
)
_AMBIGUOUS_SWITCH_RE = re.compile(
    r"^(?:switch\s+(?:tab\s+)?to\s+|switch\s+tab\s+|go\s+to\s+)(?:the\s+)?(.+)$"
)
_TYPE_RE = re.compile(r"^(?:type(?!\s+of\b)|dictate)\b[\s,.:;-]*(.+)$", re.IGNORECASE)
_TERMINAL_RE = re.compile(r"^(?:terminal|shell|bash)\b[\s,.:;-]*(.+)$", re.IGNORECASE)
_ASK_RE = re.compile(
    r"^(?:ask|assistant|hey assistant|hey keyless|answer|explain)\b[\s,.:;-]*(.+)$",
    re.IGNORECASE,
)
_BROWSER_RE = re.compile(r"^(?:browser|firefox|web)\b[\s,.:;-]*(.+)$", re.IGNORECASE)
_GAZE_PROMPT_RE = re.compile(
    r"^(?:what(?:'?s| is) this|summarize this|fill this|click this)\b"
)

_CLOSE_WINDOW_WORDS = frozenset(
    {
        "close window",
        "close this window",
        "close the window",
        "close app",
        "close this app",
        "close the app",
        "close application",
        "alt f4",
    }
)
_MINIMIZE_WINDOW_WORDS = frozenset(
    {"minimize window", "minimize this window", "minimize the window", "minimize"}
)
_MAXIMIZE_WINDOW_WORDS = frozenset(
    {"maximize window", "maximize this window", "maximize the window", "maximize"}
)
_RESTORE_WINDOW_WORDS = frozenset(
    {"unmaximize", "unmaximize window", "restore window", "restore this window"}
)
_SYNC_WINDOW_WORDS = frozenset(
    {"anchor window", "bind window", "align window", "sync window", "sink window"}
)
_NEXT_WINDOW_WORDS = frozenset(
    {
        "next window",
        "other window",
        "another window",
        "text window",
        "net window",
        "nest window",
        "neck window",
        "necks window",
        "ex window",
    }
)
_PREV_WINDOW_WORDS = frozenset({"previous window", "prev window", "last window"})
_FORBIDDEN_APP_TOKENS = frozenset(
    {
        "close",
        "open",
        "new",
        "show",
        "this",
        "that",
        "next",
        "previous",
        "prev",
        "last",
        "other",
        "another",
        "cycle",
        "switch",
        "sync",
        "align",
        "minimize",
        "maximize",
    }
)
_SAVE_ICON_PREFIXES = ("save icon as ", "remember icon as ")


def normalize_command(text: str) -> str:
    """Strip fillers/wrappers, lowercase, and strip punctuation."""
    unwrapped = strip_command_wrappers(text)
    lowered = unwrapped.lower().replace("-", " ")
    cleaned = re.sub(r"[^\w\s]", "", lowered).strip()
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = re.sub(r"\bre center\b", "recenter", cleaned)
    cleaned = re.sub(_SPOKEN_AFFIXES, "", cleaned)
    return cleaned.strip()


def parse_voice_click_command(transcript: str) -> ClickIntent | None:
    """Parse click, hover, 'type X in Y', and 'click Y and type X' commands."""
    raw_clean = transcript.strip().rstrip(".,!?").strip()
    low = raw_clean.lower()

    m_click_type = re.match(
        r"^(?:click|press|select|tap)\s+(?:(?:on|at|the|a|an)\s+)*(.+?)\s*,?\s+and\s+(?:type|enter|write)\s+(.+)$",
        raw_clean,
        flags=re.IGNORECASE,
    )
    if m_click_type:
        target = re.sub(
            r"^(?:(?:on|at|the|a|an)\s+)+", "", m_click_type.group(1).strip().lower()
        ).strip()
        text_body = m_click_type.group(2).strip()
        if target and text_body:
            return ClickIntent("type_into", target, text_body)

    m_type = re.match(
        r"^(?:type|enter|write)\s+(.+?)\s+(?:in|into|on)\s+(.+)$",
        raw_clean,
        flags=re.IGNORECASE,
    )
    if m_type:
        target = re.sub(
            r"^(?:the|a|an)\s+", "", m_type.group(2).strip().lower()
        ).strip()
        text_body = m_type.group(1).strip()
        if target and text_body:
            return ClickIntent("type_into", target, text_body)

    prefixes: tuple[tuple[str, ClickAction], ...] = (
        ("double click", "double_click"),
        ("right click", "right_click"),
        ("middle click", "click"),
        ("click", "click"),
        ("press", "click"),
        ("select", "click"),
        ("tap", "click"),
        ("hover over", "hover"),
        ("hover", "hover"),
        ("move to", "hover"),
    )
    for prefix, act in prefixes:
        if low.startswith(prefix):
            rem = low[len(prefix) :].strip()
            rem = re.sub(r"^(?:(?:on|at|the|a|an)\s+)+", "", rem).strip()
            if rem:
                return ClickIntent(act, rem)

    return None


def parse_voice_scroll_command(transcript: str) -> ScrollCommand | None:
    """Parse voice scroll commands into structured parameters."""
    cmd = transcript.lower().strip(" .,!?\"'")

    if cmd in ("stop scrolling", "stop scroll", "freeze scroll"):
        return ScrollCommand(continuous="stop", wheel_ticks=0)
    if cmd in ("scroll faster", "faster scroll"):
        return ScrollCommand(continuous="faster", wheel_ticks=0)
    if cmd in ("scroll slower", "slower scroll"):
        return ScrollCommand(continuous="slower", wheel_ticks=0)
    if cmd in (
        "auto scroll",
        "auto scroll down",
        "start scrolling",
        "keep scrolling",
        "keep scrolling down",
    ):
        return ScrollCommand(direction="down", continuous="start", wheel_ticks=0)
    if cmd in ("auto scroll up", "keep scrolling up"):
        return ScrollCommand(direction="up", continuous="start", wheel_ticks=0)

    if cmd in (
        "scroll to top", "scroll to the top", "scroll to the top of the page",
        "scroll all the way up", "all the way up", "go all the way up",
        "scroll to the very top", "scroll top", "go to top", "go to the top",
        "go to the top of the page", "top of page", "top of the page",
    ):
        return ScrollCommand(direction="top", amount="large", wheel_ticks=80)
    if cmd in (
        "scroll to bottom", "scroll to the bottom", "scroll to the bottom of the page",
        "scroll all the way down", "all the way down", "go all the way down",
        "scroll to the very bottom", "scroll bottom", "go to bottom", "go to the bottom",
        "go to the bottom of the page", "bottom of page", "bottom of the page",
    ):
        return ScrollCommand(direction="bottom", amount="large", wheel_ticks=-80)

    if cmd in ("page down", "next page"):
        return ScrollCommand(direction="down", amount="large", wheel_ticks=-11)
    if cmd in ("page up", "previous page"):
        return ScrollCommand(direction="up", amount="large", wheel_ticks=11)

    m = re.match(
        r"^scroll\s+(down|up|left|right)(?:\s+(a\s+little|a\s+bit|slightly|small|a\s+lot|much|fast|far|more))?$",
        cmd,
    )
    if m:
        direction = cast(ScrollDirection, m.group(1))
        mod = (m.group(2) or "").strip()
        amount: ScrollAmount
        if mod in ("a little", "a bit", "slightly", "small"):
            amount, ticks = "small", 3
        elif mod in ("a lot", "much", "fast", "far", "more"):
            amount, ticks = "large", 11
        else:
            amount, ticks = "normal", 6

        sign = 1 if direction in ("up", "left") else -1
        return ScrollCommand(direction=direction, amount=amount, wheel_ticks=sign * ticks)

    return None


def _parse_tab_or_window(norm: str, raw: str) -> Command | None:
    m_new_tab = _NEW_TAB_RE.match(raw.strip().rstrip(".,!?"))
    if m_new_tab:
        target = (m_new_tab.group(1) or "").strip() or None
        return NewTab(target)

    if norm in _CLOSE_WINDOW_WORDS:
        return WindowControl("close")
    if norm in _MINIMIZE_WINDOW_WORDS:
        return WindowControl("minimize")
    if norm in _MAXIMIZE_WINDOW_WORDS:
        return WindowControl("maximize")

    m_snap = _SNAP_RE.match(norm)
    if m_snap:
        return WindowSnap(cast(WindowDirection, m_snap.group(1)))
    if norm in _RESTORE_WINDOW_WORDS:
        return WindowSnap("down")

    stripped_win = _WINDOW_FILLER_RE.sub("", norm)
    if stripped_win in _NEXT_WINDOW_WORDS:
        return WindowCycle("next")
    if stripped_win in _PREV_WINDOW_WORDS:
        return WindowCycle("prev")

    m_os = _OS_APP_RE.match(norm)
    if m_os:
        target = re.sub(r"\s+(?:window|app)$", "", m_os.group(1).strip()).strip()
        if target and not (set(target.split()) & _FORBIDDEN_APP_TOKENS):
            return FocusApp(target)

    m_app_suffix = _APP_SUFFIX_RE.match(norm)
    deterministic = set(GAZE_CLICK_WORDS) | set(KEY_BINDINGS) | set(MEDIA_BINDINGS)
    if m_app_suffix and norm not in deterministic:
        target = m_app_suffix.group(1).strip()
        if (
            target
            and not (set(target.split()) & _FORBIDDEN_APP_TOKENS)
            and len(target.split()) <= 2
        ):
            return FocusApp(target)

    browser_target: str | None = None
    m_br = _BROWSER_TAB_RE.match(norm)
    if m_br:
        browser_target = (m_br.group(1) or m_br.group(2) or "").strip()
    elif _ORDINAL_TAB_RE.match(norm):
        browser_target = norm.rsplit(" ", 1)[0].strip()
    if browser_target:
        return SwitchTab(browser_target)

    m_ambig = _AMBIGUOUS_SWITCH_RE.match(norm)
    if m_ambig:
        raw_target = m_ambig.group(1).strip()
        wants_tab = raw_target.endswith(" tab")
        target = re.sub(r"\s+tab$", "", raw_target).strip()
        return AmbiguousSwitch(target, wants_tab)

    return None


_DOMAIN_TARGET_RE = re.compile(
    r"^(?:https?://)?[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|org|net|io|ai|dev|app|co|gg|tv|me|edu|gov|ca|uk|de|fr|jp|xyz|sh|so|cloud|tech|news|info|page|site|online|store|live|fm|to|ly|ch|nl|eu)(?:/[^\s]*)?$",
    re.IGNORECASE,
)
_OPEN_CMD_RE = re.compile(
    r"^(?:open|launch|go\s+to|visit|navigate\s+to)\s+(?:the\s+)?(.+?)(?:\s+(in\s+(?:a\s+)?new\s+tab|on\s+(?:a\s+)?new\s+tab|in\s+(?:the\s+)?browser|on\s+the\s+web|website|web|desktop\s+app|desktop|app))?[.!?]*$",
    re.IGNORECASE,
)
_SEARCH_CMD_RE = re.compile(
    r"^(?:search(?:\s+for)?|google|look\s+up)\s+(.+?)(?:\s+on\s+(google|youtube))?[.!?]*$",
    re.IGNORECASE,
)
_UI_ACTION_VERB_RE = re.compile(
    r"^(close|hide|show|toggle|collapse|expand|open)\s+(?:the\s+)?(sidebar|side\s+bar|menu|panel|drawer|settings|notifications|profile|inspector|console|search\s+bar|search\s+box|filters?|details?)(?:\s+(?:on|in)\s+.+)?[.!?]*$",
    re.IGNORECASE,
)
_HIT_KEY_RE = re.compile(
    r"^(?:hit|press|tap)\s+(?:the\s+)?(enter|return|escape|esc|tab|space|backspace|delete|up|down|left|right)(?:\s+key)?$",
    re.IGNORECASE,
)
_NATURAL_KEY_ALIASES: dict[str, KeyAction] = {
    "copy that": KeyAction("copy", keys=("LEFTCTRL", "C")),
    "copy this": KeyAction("copy", keys=("LEFTCTRL", "C")),
    "copy it": KeyAction("copy", keys=("LEFTCTRL", "C")),
    "paste that": KeyAction("paste", keys=("LEFTCTRL", "V")),
    "paste this": KeyAction("paste", keys=("LEFTCTRL", "V")),
    "paste it": KeyAction("paste", keys=("LEFTCTRL", "V")),
    "undo that": KeyAction("undo", keys=("LEFTCTRL", "Z")),
    "redo that": KeyAction("redo", keys=("LEFTCTRL", "LEFTSHIFT", "Z")),
    "delete that line": KeyAction("delete_line", "delete_line"),
    "go back": KeyAction("nav_back", keys=("LEFTALT", "LEFT")),
    "navigate back": KeyAction("nav_back", keys=("LEFTALT", "LEFT")),
    "go forward": KeyAction("nav_forward", keys=("LEFTALT", "RIGHT")),
    "refresh": KeyAction("refresh", keys=("LEFTCTRL", "R")),
    "refresh page": KeyAction("refresh", keys=("LEFTCTRL", "R")),
    "refresh the page": KeyAction("refresh", keys=("LEFTCTRL", "R")),
    "reload": KeyAction("refresh", keys=("LEFTCTRL", "R")),
    "reload page": KeyAction("refresh", keys=("LEFTCTRL", "R")),
    "reload the page": KeyAction("refresh", keys=("LEFTCTRL", "R")),
    "close tab": KeyAction("close_tab", keys=("LEFTCTRL", "W")),
    "close this tab": KeyAction("close_tab", keys=("LEFTCTRL", "W")),
    "close the tab": KeyAction("close_tab", keys=("LEFTCTRL", "W")),
    "next tab": KeyAction("next_tab", keys=("LEFTCTRL", "TAB")),
    "go to next tab": KeyAction("next_tab", keys=("LEFTCTRL", "TAB")),
    "go to the next tab": KeyAction("next_tab", keys=("LEFTCTRL", "TAB")),
    "switch to next tab": KeyAction("next_tab", keys=("LEFTCTRL", "TAB")),
    "switch to the next tab": KeyAction("next_tab", keys=("LEFTCTRL", "TAB")),
    "previous tab": KeyAction("prev_tab", keys=("LEFTCTRL", "LEFTSHIFT", "TAB")),
    "go to previous tab": KeyAction("prev_tab", keys=("LEFTCTRL", "LEFTSHIFT", "TAB")),
    "go to the previous tab": KeyAction("prev_tab", keys=("LEFTCTRL", "LEFTSHIFT", "TAB")),
    "switch to previous tab": KeyAction("prev_tab", keys=("LEFTCTRL", "LEFTSHIFT", "TAB")),
    "switch to the previous tab": KeyAction("prev_tab", keys=("LEFTCTRL", "LEFTSHIFT", "TAB")),
}
_KNOWN_APPS_AND_SITES = frozenset(
    {
        "youtube", "youtube music", "gmail", "mail", "google", "github", "reddit",
        "x", "twitter", "gemini", "chatgpt", "claude", "notion", "figma", "linear",
        "netflix", "wikipedia", "hacker news", "amazon", "linkedin", "twitch",
        "google calendar", "google docs", "google drive", "google maps",
        "chrome", "google chrome", "safari", "firefox", "arc", "brave",
        "terminal", "iterm", "finder", "slack", "discord", "spotify", "notes",
        "messages", "calendar", "vscode", "vs code", "visual studio code", "cursor",
        "xcode", "system settings", "activity monitor", "preview",
    }
)


def parse_command(
    transcript: str,
    *,
    click_grounding: bool = True,
    firefox_tab_control: bool = False,
) -> Command:
    """Turn a transcript into exactly one typed command."""
    raw = transcript.strip()
    if not raw:
        return Empty()

    clean_raw = strip_command_wrappers(raw)
    if not clean_raw:
        return Empty()
    norm = normalize_command(clean_raw)
    if not norm:
        return Empty()

    if norm in GAZE_CLICK_WORDS:
        action, button, double = GAZE_CLICK_WORDS[norm]
        return GazeClick(action, button, double)

    if norm in MEDIA_BINDINGS:
        dom_action, fallback_key = MEDIA_BINDINGS[norm]
        return Media(dom_action, fallback_key)

    if norm in _SYNC_WINDOW_WORDS:
        return SyncWindow()

    nat_key = _NATURAL_KEY_ALIASES.get(norm)
    if nat_key is not None:
        return nat_key

    m_hit = _HIT_KEY_RE.match(norm)
    if m_hit:
        k_tok = m_hit.group(1).lower()
        k_alias = {"return": "enter", "esc": "escape"}.get(k_tok, k_tok)
        hit_action = KEY_BINDINGS.get(k_alias) or KEY_BINDINGS.get(f"press {k_alias}")
        if hit_action is not None:
            return hit_action

    scroll_command = parse_voice_scroll_command(clean_raw)
    if scroll_command is not None:
        return Scroll(scroll_command)

    if click_grounding:
        m_ui = _UI_ACTION_VERB_RE.match(clean_raw)
        if m_ui:
            verb = m_ui.group(1).lower()
            noun = m_ui.group(2).lower().replace("side bar", "sidebar")
            return ClickIntent("click", f"{verb} {noun}")

    m_search = _SEARCH_CMD_RE.match(clean_raw)
    if m_search:
        q = m_search.group(1).strip()
        engine = (m_search.group(2) or "google").lower()
        if q:
            return FocusApp(f"search:{engine}:{q}")

    m_open = _OPEN_CMD_RE.match(clean_raw)
    if m_open:
        raw_tgt = m_open.group(1).strip().strip(".,!?")
        hint = (m_open.group(2) or "").strip().lower()
        low_tgt = raw_tgt.lower()
        if low_tgt in ("a new tab", "new tab"):
            return NewTab(None)
        if hint in ("desktop", "desktop app", "app"):
            if raw_tgt and not (set(low_tgt.split()) & _FORBIDDEN_APP_TOKENS):
                return FocusApp(f"app:{raw_tgt}")
        elif hint:
            if _DOMAIN_TARGET_RE.match(raw_tgt) or low_tgt in _KNOWN_APPS_AND_SITES:
                return FocusApp(f"web:{raw_tgt}")
        elif _DOMAIN_TARGET_RE.match(raw_tgt) or low_tgt in _KNOWN_APPS_AND_SITES:
            return FocusApp(raw_tgt)

    window_command = _parse_tab_or_window(norm, clean_raw)
    if (
        isinstance(window_command, NewTab)
        and window_command.query is not None
        and not firefox_tab_control
    ):
        window_command = None
    if window_command is not None:
        return window_command

    if click_grounding and norm.startswith(_SAVE_ICON_PREFIXES):
        icon_name = re.split(r"\bas\b", clean_raw, maxsplit=1, flags=re.IGNORECASE)[1]
        return SaveIcon(icon_name.strip(" .,!?\"'"))

    key_action = KEY_BINDINGS.get(norm)
    if key_action is not None:
        return key_action

    if click_grounding:
        click_intent = parse_voice_click_command(clean_raw)
        if click_intent is not None:
            return click_intent

    m_type = _TYPE_RE.match(clean_raw)
    if m_type:
        body = strip_hesitations(m_type.group(1)).strip()
        if body.strip(" .,!?;:"):
            return TypeText(body)

    m_term = _TERMINAL_RE.match(clean_raw)
    if m_term:
        return Terminal(m_term.group(1).strip())

    m_ask = _ASK_RE.match(clean_raw)
    if m_ask:
        return Ask(m_ask.group(1).strip())

    if _GAZE_PROMPT_RE.match(norm):
        return Ask(clean_raw)

    m_browser = _BROWSER_RE.match(clean_raw)
    if m_browser:
        return BrowserInstruction(m_browser.group(1).strip())

    return Unmatched()
