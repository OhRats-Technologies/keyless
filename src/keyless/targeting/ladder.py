"""Target-resolution ladder: LLM-only semantic selection across DOM, AX, OCR, and VLM crops.

All keyword/fuzzy heuristic scorers are removed. Each rung passes candidates from its
source tier to the LLM (or VLM for Set-of-Marks screenshot crops) so target grounding
relies exclusively on natural-language understanding by the model.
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
    LLM_SELECT = "llm_select"
    VLM_SOM = "vlm_som"


@dataclass(frozen=True)
class Rung:
    """One escalation step: which candidates to offer to the LLM/VLM."""

    tier: Tier
    sources: frozenset[str]
    scorer: Scorer
    threshold: float = 0.0


#: Kept for config-schema compatibility; LLM selection does not apply fuzzy thresholds.
KEYWORD_THRESHOLD = 82.0

LADDER: tuple[Rung, ...] = (
    Rung(Tier.DOM, frozenset({"dom"}), Scorer.LLM_SELECT, 0.0),
    Rung(Tier.ACCESSIBILITY, frozenset({"ax"}), Scorer.LLM_SELECT, 0.0),
    Rung(Tier.SCREEN, frozenset({"ocr", "visual"}), Scorer.LLM_SELECT, 0.0),
    Rung(Tier.VLM, frozenset({"ocr", "visual"}), Scorer.VLM_SOM, 0.0),
)


def ladder_for_threshold(threshold: float) -> tuple[Rung, ...]:
    """Validate threshold range for config compatibility and return the LLM-only ladder."""
    if not 0.0 <= float(threshold) <= 100.0:
        raise ValueError(f"keyword threshold must be in [0, 100], got {threshold!r}")
    return tuple(replace(rung) for rung in LADDER)


_LABELS: dict[Tier, str] = {
    Tier.DOM: "Tier-0 Browser DOM (LLM)",
    Tier.ACCESSIBILITY: "Tier-0.5 Desktop AX (LLM)",
    Tier.SCREEN: "Tier-1 Screen OCR (LLM)",
    Tier.VLM: "Tier-2 Gaze-SoM (VLM)",
}

__all__ = [
    "KEYWORD_THRESHOLD",
    "LADDER",
    "Rung",
    "Scorer",
    "Tier",
    "ladder_for_threshold",
]
