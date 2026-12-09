"""Pure acoustic speech-frame detection and transcript gating for the always-on listener.

No keyword/prefix heuristic matching lives here: every non-empty spoken transcript
flows directly to the LLM for natural-language understanding (the LLM itself returns
`ignore` for casual speech). Only explicit sleep/wake control and empty-audio silence
are handled at the microphone gate.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

import numpy as np

_SLEEP_PHRASES = frozenset({"go to sleep", "stop listening"})
_WAKE_PHRASE = "wake up"
_FILLERS = ("uh ", "um ", "mm ", "hmm ", "hey ", "please ", "can you ", "could you ")

# Retained as an empty tuple for backwards-compatible imports; prefix heuristics are removed.
_VALID_COMMAND_PREFIXES: tuple[str, ...] = ()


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
    """All non-empty natural-language speech is eligible for LLM interpretation."""
    return bool(clean_transcript(text))


def classify_transcript(
    text: str,
    *,
    sleeping: bool,
    require_command_prefix: bool = False,  # noqa: ARG001 - heuristic prefix gating removed
) -> TranscriptDecision:
    """Pass every non-empty spoken transcript straight to the LLM (except sleep/wake)."""
    clean = clean_transcript(text)
    if not clean or len(clean) < 2:
        return TranscriptDecision(TranscriptAction.SILENCE)
    if clean in _SLEEP_PHRASES:
        return TranscriptDecision(TranscriptAction.SLEEP)
    if clean == _WAKE_PHRASE:
        return TranscriptDecision(TranscriptAction.WAKE)
    if sleeping:
        return TranscriptDecision(TranscriptAction.IGNORE)
    return TranscriptDecision(TranscriptAction.DISPATCH, text=text.strip())
