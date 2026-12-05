"""Pure speech-frame and transcript gating for the always-on listener.

Audio analysis and text classification live here, away from the capture loop,
so the listener driver only has to sequence events.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

import numpy as np

# Common STT hallucinations on silence, sighs, or mic bumps
_HALLUCINATIONS = frozenset(
    {
        "thank you",
        "thanks for watching",
        "thank you for watching",
        "subtitles by",
        "you",
        "okay",
        "oh",
        "uh",
        "um",
        "hmm",
        "bye",
        "mbc",
    }
)

_SLEEP_PHRASES = frozenset({"go to sleep", "stop listening"})
_WAKE_PHRASE = "wake up"
_FILLERS = ("uh ", "um ", "mm ", "hmm ", "hey ", "please ", "can you ", "could you ")

# Prefixes accepted as hands-free commands without a wake word. Kept as a tuple
# because transcript matching uses ``str.startswith`` and downstream tests read it.
_VALID_COMMAND_PREFIXES = (
    "click",
    "left click",
    "double click",
    "right click",
    "middle click",
    "press",
    "select",
    "tap",
    "hover",
    "move to",
    "move window",
    "move the window",
    "move this window",
    "snap",
    "tile",
    "split",
    "add split view",
    "exit split view",
    "unsplit",
    "separate",
    "swap",
    "reverse",
    "flip",
    "left pane",
    "right pane",
    "left split",
    "right split",
    "left tab",
    "right tab",
    "other pane",
    "next pane",
    "window left",
    "window right",
    "unmaximize",
    "restore window",
    "type",
    "dictate",
    "enter",
    "write",
    "scroll",
    "auto scroll",
    "start scrolling",
    "stop scrolling",
    "stop scroll",
    "freeze scroll",
    "keep scrolling",
    "faster scroll",
    "slower scroll",
    "go to top",
    "go to bottom",
    "top of page",
    "bottom of page",
    "save icon",
    "remember icon",
    "calibrate center",
    "anchor window",
    "bind window",
    "sync window",
    "sink window",
    "align window",
    "page up",
    "page down",
    "next page",
    "previous page",
    "back",
    "go back",
    "forward",
    "go forward",
    "pause",
    "play",
    "resume",
    "mute",
    "unmute",
    "fullscreen",
    "exit fullscreen",
    "theater mode",
    "theatre mode",
    "captions",
    "subtitles",
    "miniplayer",
    "mini player",
    "copy",
    "paste",
    "cut",
    "undo",
    "redo",
    "select all",
    "delete line",
    "escape",
    "tab",
    "space",
    "backspace",
    "close",
    "new tab",
    "create new tab",
    "next tab",
    "previous tab",
    "prev tab",
    "last tab",
    "first tab",
    "second tab",
    "third tab",
    "fourth tab",
    "fifth tab",
    "switch",
    "alt tab",
    "alt grave",
    "focus",
    "open",
    "previous window",
    "prev window",
    "next window",
    "last window",
    "overview",
    "show windows",
    "next workspace",
    "previous workspace",
    "workspace",
    "go to tab",
    "open tab",
    "tab ",
    "terminal",
    "shell",
    "bash",
    "browser",
    "browse",
    "playwright",
    "firefox",
    "web",
    "search",
    "google",
    "look up",
    "look for",
    "go to",
    "navigate to",
    "watch",
    "find",
    "show me",
    "pull up",
    "youtube",
    "check",
    "weather",
    "what is the weather",
    "what's the weather",
    "summarize",
    "read this",
    "what does this page",
    "reload",
    "refresh",
    "confirm",
    "approve",
    "cancel",
    "abort",
    "stop",
    "what's this",
    "what is this",
    "summarize this",
    "fill this",
    "ask",
    "assistant",
    "hey assistant",
    "hey keyless",
    "answer",
    "explain",
    "stop listening",
    "go to sleep",
    "wake up",
)

_ACTION_KEYWORDS = frozenset(
    {
        "click",
        "press",
        "tap",
        "scroll",
        "window",
        "tab",
        "minimize",
        "maximize",
        "play",
        "pause",
        "mute",
        "fullscreen",
        "focus",
        "switch",
        "open",
        "close",
        "type",
        "terminal",
        "ask",
        "explain",
        "check",
        "weather",
        "youtube",
        "search",
        "find",
        "playwright",
    }
)


class TranscriptAction(StrEnum):
    """What the transcript should do once the confidence gates pass."""

    DISPATCH = "dispatch"
    SLEEP = "sleep"
    WAKE = "wake"
    IGNORE = "ignore"
    SILENCE = "silence"


@dataclass(frozen=True)
class TranscriptDecision:
    action: TranscriptAction
    text: str = ""


def is_speech_frame(samples: np.ndarray, noise_floor: float, *, sample_rate: int = 16000) -> bool:
    """Fast spectral voice-band detector (250Hz..3400Hz human speech formants)."""
    rms = float(np.sqrt(np.mean(samples * samples) + 1e-12))
    if rms < max(0.015, noise_floor * 2.8):
        return False
    spec = np.abs(np.fft.rfft(samples))
    freqs = np.fft.rfftfreq(len(samples), d=1.0 / sample_rate)
    voice_band = float(np.sum(spec[(freqs >= 250) & (freqs <= 3400)] ** 2))
    total_band = float(np.sum(spec**2) + 1e-9)
    return (voice_band / total_band) > 0.42


def update_noise_floor(noise_floor: float, rms: float) -> float:
    return 0.98 * noise_floor + 0.02 * max(0.002, rms)


def clean_transcript(text: str) -> str:
    clean = (text or "").lower().strip(" .,!?\"'")
    clean = clean.replace("-", " ")
    clean = " ".join(clean.split())
    return clean.replace("re center", "recenter")


def strip_fillers(text: str) -> str:
    stripped = text
    for _ in range(3):
        previous = stripped
        for filler in _FILLERS:
            if stripped.startswith(filler):
                stripped = stripped[len(filler) :].strip()
        if stripped == previous:
            break
    return stripped


def is_command(text: str) -> bool:
    if text.startswith(_VALID_COMMAND_PREFIXES):
        return True
    if text.endswith((" window", " app", " tab")) and 2 <= len(text.split()) <= 6:
        return True
    return any(keyword in text.split() for keyword in _ACTION_KEYWORDS)


def classify_transcript(
    text: str,
    *,
    sleeping: bool,
    require_command_prefix: bool,
) -> TranscriptDecision:
    """Map one STT result to the listener action it implies."""
    clean = clean_transcript(text)
    if not clean or clean in _HALLUCINATIONS or len(clean) < 3:
        return TranscriptDecision(TranscriptAction.SILENCE)
    if clean in _SLEEP_PHRASES:
        return TranscriptDecision(TranscriptAction.SLEEP)
    if clean == _WAKE_PHRASE:
        return TranscriptDecision(TranscriptAction.WAKE)
    if sleeping:
        return TranscriptDecision(TranscriptAction.IGNORE)

    stripped = strip_fillers(clean)
    if require_command_prefix and not is_command(stripped):
        return TranscriptDecision(TranscriptAction.IGNORE)
    return TranscriptDecision(TranscriptAction.DISPATCH, text=text.strip())
