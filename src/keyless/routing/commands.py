"""Typed voice-command union.

Parsing produces exactly one of these frozen dataclasses; the executor is the only
place that performs side effects. Vocabulary tables live here so parsing and
execution cannot drift apart.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, TypeAlias

from keyless.platform.keys import BUTTON_LEFT, BUTTON_MIDDLE, BUTTON_RIGHT

ClickAction = Literal["click", "double_click", "right_click", "hover", "type_into"]
ScrollDirection = Literal["down", "up", "left", "right", "top", "bottom"]
ScrollAmount = Literal["small", "normal", "large"]
ContinuousScroll = Literal["", "start", "stop", "faster", "slower"]
WindowDirection = Literal["left", "right", "up", "down"]
WindowControlKind = Literal["close", "minimize", "maximize"]
CycleDirection = Literal["next", "prev"]
KeyActionKind = Literal[
    "keys",
    "scroll",
    "cycle_next",
    "cycle_prev",
    "delete_line",
]


@dataclass(frozen=True)
class DispatchResult:
    """Outcome of routing a spoken transcript."""

    route: str
    transcript: str
    detail: str
    payload: dict[str, Any] | None = None


@dataclass(frozen=True)
class ClickIntent:
    """Parsed action verb and target description from a speech transcript."""

    action: ClickAction
    target_query: str
    text_to_type: str = ""


@dataclass(frozen=True)
class ScrollCommand:
    """Parsed scroll direction, step size, or continuous auto-scroll action."""

    direction: ScrollDirection = "down"
    amount: ScrollAmount = "normal"
    continuous: ContinuousScroll = ""
    wheel_ticks: int = -6


@dataclass(frozen=True)
class Empty:
    pass


@dataclass(frozen=True)
class GazeClick:
    action: str
    button: int
    double: bool = False


@dataclass(frozen=True)
class Media:
    dom_action: str
    fallback_key: str


@dataclass(frozen=True)
class KeyAction:
    detail: str
    kind: KeyActionKind = "keys"
    keys: tuple[str, ...] = ()


@dataclass(frozen=True)
class WindowCycle:
    direction: CycleDirection


@dataclass(frozen=True)
class WindowControl:
    kind: WindowControlKind


@dataclass(frozen=True)
class WindowSnap:
    direction: WindowDirection


@dataclass(frozen=True)
class FocusApp:
    target: str


@dataclass(frozen=True)
class SwitchTab:
    target: str


@dataclass(frozen=True)
class AmbiguousSwitch:
    target: str
    wants_tab: bool


@dataclass(frozen=True)
class NewTab:
    query: str | None


@dataclass(frozen=True)
class SyncWindow:
    pass


@dataclass(frozen=True)
class SaveIcon:
    name: str


@dataclass(frozen=True)
class Scroll:
    command: ScrollCommand


@dataclass(frozen=True)
class TypeText:
    text: str


@dataclass(frozen=True)
class Terminal:
    instruction: str


@dataclass(frozen=True)
class Ask:
    question: str


@dataclass(frozen=True)
class BrowserInstruction:
    instruction: str


@dataclass(frozen=True)
class DictateText:
    text: str


@dataclass(frozen=True)
class Unmatched:
    pass


Command: TypeAlias = (
    Empty
    | GazeClick
    | Media
    | KeyAction
    | WindowCycle
    | WindowControl
    | WindowSnap
    | FocusApp
    | SwitchTab
    | AmbiguousSwitch
    | NewTab
    | SyncWindow
    | SaveIcon
    | Scroll
    | ClickIntent
    | TypeText
    | Terminal
    | Ask
    | BrowserInstruction
    | DictateText
    | Unmatched
)


# Exact normalized phrases that click at the live gaze point.
GAZE_CLICK_WORDS: dict[str, tuple[str, int, bool]] = {
    "click": ("click_left", BUTTON_LEFT, False),
    "click here": ("click_left", BUTTON_LEFT, False),
    "click now": ("click_left", BUTTON_LEFT, False),
    "click it": ("click_left", BUTTON_LEFT, False),
    "click that": ("click_left", BUTTON_LEFT, False),
    "tap": ("click_left", BUTTON_LEFT, False),
    "tap here": ("click_left", BUTTON_LEFT, False),
    "left click": ("click_left", BUTTON_LEFT, False),
    "right click": ("click_right", BUTTON_RIGHT, False),
    "middle click": ("click_middle", BUTTON_MIDDLE, False),
    "double click": ("double_click", BUTTON_LEFT, True),
}

# Exact normalized phrases that act on media through the Firefox DOM bridge,
# falling back to a hardware media key.
MEDIA_BINDINGS: dict[str, tuple[str, str]] = {
    "pause": ("pause", "PLAYPAUSE"),
    "pause video": ("pause", "PLAYPAUSE"),
    "pause the video": ("pause", "PLAYPAUSE"),
    "play": ("play", "PLAYPAUSE"),
    "play video": ("play", "PLAYPAUSE"),
    "play the video": ("play", "PLAYPAUSE"),
    "resume": ("resume", "PLAYPAUSE"),
    "resume video": ("resume", "PLAYPAUSE"),
    "mute": ("mute", "MUTE"),
    "mute video": ("mute", "MUTE"),
    "mute audio": ("mute", "MUTE"),
    "unmute": ("unmute", "MUTE"),
    "unmute video": ("unmute", "MUTE"),
    "unmute audio": ("unmute", "MUTE"),
    "fullscreen": ("fullscreen", "F"),
    "full screen": ("fullscreen", "F"),
    "exit fullscreen": ("exit_fullscreen", "ESC"),
    "exit full screen": ("exit_fullscreen", "ESC"),
}

# Exact normalized phrases bound to a key combination or a special executor action.
KEY_BINDINGS: dict[str, KeyAction] = {
    "scroll down": KeyAction("scroll_down", "scroll", ("SCROLL_DOWN",)),
    "scroll up": KeyAction("scroll_up", "scroll", ("SCROLL_UP",)),
    "page down": KeyAction("page_down", keys=("PAGEDOWN",)),
    "page up": KeyAction("page_up", keys=("PAGEUP",)),
    "go back": KeyAction("nav_back", keys=("LEFTALT", "LEFT")),
    "back": KeyAction("nav_back", keys=("LEFTALT", "LEFT")),
    "go forward": KeyAction("nav_forward", keys=("LEFTALT", "RIGHT")),
    "forward": KeyAction("nav_forward", keys=("LEFTALT", "RIGHT")),
    "copy": KeyAction("copy", keys=("LEFTCTRL", "C")),
    "paste": KeyAction("paste", keys=("LEFTCTRL", "V")),
    "cut": KeyAction("cut", keys=("LEFTCTRL", "X")),
    "undo": KeyAction("undo", keys=("LEFTCTRL", "Z")),
    "redo": KeyAction("redo", keys=("LEFTCTRL", "LEFTSHIFT", "Z")),
    "select all": KeyAction("select_all", keys=("LEFTCTRL", "A")),
    "close tab": KeyAction("close_tab", keys=("LEFTCTRL", "W")),
    "new tab": KeyAction("new_tab", keys=("LEFTCTRL", "T")),
    "next tab": KeyAction("next_tab", keys=("LEFTCTRL", "TAB")),
    "previous tab": KeyAction("prev_tab", keys=("LEFTCTRL", "LEFTSHIFT", "TAB")),
    "prev tab": KeyAction("prev_tab", keys=("LEFTCTRL", "LEFTSHIFT", "TAB")),
    "switch tab": KeyAction("os_window_next", "cycle_next"),
    "switch window": KeyAction("os_window_next", "cycle_next"),
    "switch app": KeyAction("os_window_next", "cycle_next"),
    "cycle window": KeyAction("os_window_next", "cycle_next"),
    "alt tab": KeyAction("os_alt_tab", keys=("LEFTALT", "TAB")),
    "next window": KeyAction("os_window_next", "cycle_next"),
    "previous window": KeyAction("os_window_prev", "cycle_prev"),
    "prev window": KeyAction("os_window_prev", "cycle_prev"),
    "last window": KeyAction("os_window_prev", "cycle_prev"),
    "switch back": KeyAction(
        "os_alt_shift_tab", keys=("LEFTALT", "LEFTSHIFT", "TAB")
    ),
    "switch same app": KeyAction("os_alt_grave", keys=("LEFTALT", "GRAVE")),
    "next app window": KeyAction("os_alt_grave", keys=("LEFTALT", "GRAVE")),
    "alt grave": KeyAction("os_alt_grave", keys=("LEFTALT", "GRAVE")),
    "overview": KeyAction("os_overview", keys=("LEFTMETA",)),
    "show windows": KeyAction("os_overview", keys=("LEFTMETA",)),
    "activities": KeyAction("os_overview", keys=("LEFTMETA",)),
    "next workspace": KeyAction(
        "os_workspace_next", keys=("LEFTCTRL", "LEFTALT", "RIGHT")
    ),
    "workspace right": KeyAction(
        "os_workspace_next", keys=("LEFTCTRL", "LEFTALT", "RIGHT")
    ),
    "previous workspace": KeyAction(
        "os_workspace_prev", keys=("LEFTCTRL", "LEFTALT", "LEFT")
    ),
    "prev workspace": KeyAction(
        "os_workspace_prev", keys=("LEFTCTRL", "LEFTALT", "LEFT")
    ),
    "workspace left": KeyAction(
        "os_workspace_prev", keys=("LEFTCTRL", "LEFTALT", "LEFT")
    ),
    "enter": KeyAction("enter", keys=("ENTER",)),
    "press enter": KeyAction("enter", keys=("ENTER",)),
    "escape": KeyAction("escape", keys=("ESC",)),
    "press escape": KeyAction("escape", keys=("ESC",)),
    "tab": KeyAction("tab", keys=("TAB",)),
    "space": KeyAction("space", keys=("SPACE",)),
    "backspace": KeyAction("backspace", keys=("BACKSPACE",)),
    "delete line": KeyAction("delete_line", "delete_line"),
}
