"""Pure transcript parsing into the typed command union.

Nothing here performs I/O, touches the pointer, or reads runtime state. The only
input is the transcript text plus whether click grounding is available, which
decides whether a targeted click can consume the utterance.
"""

from __future__ import annotations

import re
from typing import cast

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
    r"^(?:switch\s+browser\s+tab\s+(?:to\s+)?|go\s+to\s+tab\s+|open\s+tab\s+|tab\s+)(.+)$"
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
    """Lowercase, strip punctuation and leading filler words from a transcript."""
    lowered = text.lower().replace("-", " ")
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

    if cmd in ("scroll to top", "scroll top", "go to top", "top of page"):
        return ScrollCommand(direction="top", amount="large", wheel_ticks=25)
    if cmd in ("scroll to bottom", "scroll bottom", "go to bottom", "bottom of page"):
        return ScrollCommand(direction="bottom", amount="large", wheel_ticks=-25)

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
        browser_target = m_br.group(1).strip()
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

    norm = normalize_command(raw)

    if norm in GAZE_CLICK_WORDS:
        action, button, double = GAZE_CLICK_WORDS[norm]
        return GazeClick(action, button, double)

    if norm in MEDIA_BINDINGS:
        dom_action, fallback_key = MEDIA_BINDINGS[norm]
        return Media(dom_action, fallback_key)

    if norm in _SYNC_WINDOW_WORDS:
        return SyncWindow()

    window_command = _parse_tab_or_window(norm, raw)
    if (
        isinstance(window_command, NewTab)
        and window_command.query is not None
        and not firefox_tab_control
    ):
        window_command = None
    if window_command is not None:
        return window_command

    if click_grounding and norm.startswith(_SAVE_ICON_PREFIXES):
        icon_name = re.split(r"\bas\b", raw, maxsplit=1, flags=re.IGNORECASE)[1]
        return SaveIcon(icon_name.strip(" .,!?\"'"))

    scroll_command = parse_voice_scroll_command(raw)
    if scroll_command is not None:
        return Scroll(scroll_command)

    key_action = KEY_BINDINGS.get(norm)
    if key_action is not None:
        return key_action

    if click_grounding:
        click_intent = parse_voice_click_command(raw)
        if click_intent is not None:
            return click_intent

    raw_no_filler = re.sub(
        r"^(?:(?:uh|um|mm|hmm|yeah|okay|ok|hey|so|alright|please|can you|could you)[\s,]+)+",
        "",
        raw,
        flags=re.IGNORECASE,
    ).strip()
    m_type = _TYPE_RE.match(raw_no_filler)
    if m_type:
        return TypeText(m_type.group(1).strip())

    m_term = _TERMINAL_RE.match(raw)
    if m_term:
        return Terminal(m_term.group(1).strip())

    m_ask = _ASK_RE.match(raw)
    if m_ask:
        return Ask(m_ask.group(1).strip())

    m_browser = _BROWSER_RE.match(raw)
    if m_browser:
        return BrowserInstruction(m_browser.group(1).strip())
    if _GAZE_PROMPT_RE.match(norm):
        return BrowserInstruction(raw)

    return Unmatched()
