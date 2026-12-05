"""Target-resolution ladder, as data.

A rung is one ``(tier, source filter, scorer)`` triple.  Resolution walks the
ladder in order and stops at the first rung that finds a target, so the order
below *is* the trust order: the browser DOM carries the most semantics, the
desktop accessibility tree next, the raw screen (OCR/visual boxes) last, and
the vision model only when every keyword rung missed.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from enum import Enum, unique


@unique
class Tier(Enum):
    DOM = "dom"
    ACCESSIBILITY = "ax"
    SCREEN = "screen"
    VLM = "vlm"

    @property
    def label(self) -> str:
        return _LABELS[self]


@unique
class Scorer(Enum):
    KEYWORD = "keyword"
    VLM_SOM = "vlm_som"


@dataclass(frozen=True)
class Rung:
    """One escalation step: which candidates to score and with what."""

    tier: Tier
    sources: frozenset[str]
    scorer: Scorer
    threshold: float


#: Default similarity a keyword rung must clear (config ``gaze_keyword_threshold``).
KEYWORD_THRESHOLD = 82.0

LADDER: tuple[Rung, ...] = (
    Rung(Tier.DOM, frozenset({"dom"}), Scorer.KEYWORD, KEYWORD_THRESHOLD),
    Rung(Tier.ACCESSIBILITY, frozenset({"ax"}), Scorer.KEYWORD, KEYWORD_THRESHOLD),
    Rung(Tier.SCREEN, frozenset({"ocr", "visual"}), Scorer.KEYWORD, KEYWORD_THRESHOLD),
    Rung(Tier.VLM, frozenset({"ocr", "visual"}), Scorer.VLM_SOM, 0.0),
)


def ladder_for_threshold(threshold: float) -> tuple[Rung, ...]:
    """The ladder with every keyword rung's cutoff set to ``threshold``."""
    if not 0.0 <= float(threshold) <= 100.0:
        raise ValueError(f"keyword threshold must be in [0, 100], got {threshold!r}")
    return tuple(
        replace(rung, threshold=float(threshold))
        if rung.scorer is Scorer.KEYWORD
        else rung
        for rung in LADDER
    )


_LABELS: dict[Tier, str] = {
    Tier.DOM: "Tier-0 Browser DOM",
    Tier.ACCESSIBILITY: "Tier-0.5 Desktop AT-SPI",
    Tier.SCREEN: "Tier-1 Keyword",
    Tier.VLM: "Tier-2 Gaze-SoM",
}

__all__ = [
    "KEYWORD_THRESHOLD",
    "LADDER",
    "Rung",
    "Scorer",
    "Tier",
    "ladder_for_threshold",
]
