"""Wake word for always-on voice: "Hey Keyless" / "Hey Killer" and close variants.

Matching happens after ASR, on the cleaned transcript. A bare wake word opens a
short window so the next utterance ("open YouTube") needs no wake word; a wake
word with a command dispatches it directly.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from keyless.voice.speech_gate import clean_transcript, strip_fillers

DEFAULT_WINDOW_S = 8.0

# `strip_fillers` already removes a leading "hey"; the rest are optional here.
_WAKE_RE = re.compile(
    r"^(?:(?:hi|hello|ok|okay|yo)\s+)?"
    r"(?:keyless|key\s*less|keyles|keylus|keless|key\s*lace|keylos|kilos|killers?)\b"
    r"[\s,.:;!?\-]*",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class WakeDecision:
    """What one transcript means for the wake gate."""

    accepted: bool          # a command is present
    text: str               # the command, without the wake phrase
    woke: bool = False      # the wake phrase was heard (play the cue)
    freeform: bool = False  # intent established: skip the command-prefix gate


def strip_wake_word(text: str) -> tuple[bool, str]:
    """(heard, remainder) for a transcript that may start with the wake phrase."""
    clean = strip_fillers(clean_transcript(text))
    match = _WAKE_RE.match(clean)
    if match is None:
        return False, (text or "").strip()
    return True, clean[match.end():].strip()


class WakeGate:
    """Stateful: a bare wake opens a one-command window."""

    def __init__(self, *, enabled: bool = True, window_s: float = DEFAULT_WINDOW_S) -> None:
        self._enabled = enabled
        self._window = window_s
        self._until = float("-inf")

    def accept(self, text: str, now: float) -> WakeDecision:
        if not self._enabled:
            return WakeDecision(True, (text or "").strip())
        heard, remainder = strip_wake_word(text)
        if heard:
            if remainder:
                self._until = float("-inf")
                return WakeDecision(True, remainder, woke=True, freeform=True)
            self._until = now + self._window
            return WakeDecision(False, "", woke=True, freeform=True)
        if now <= self._until:
            self._until = float("-inf")
            return WakeDecision(True, (text or "").strip(), freeform=True)
        return WakeDecision(False, (text or "").strip())
