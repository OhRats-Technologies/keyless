"""Spoken-target resolution: the ladder from DOM to accessibility to VLM.

Routing parses and dispatches; this package decides *what* a spoken target
refers to.  It consumes canonical :class:`keyless.gaze.candidates.Candidate`
values from the shared candidate pipeline and returns ranked targets; side
effects stay in the routing executor.
"""

from keyless.targeting.ladder import (
    KEYWORD_THRESHOLD,
    LADDER,
    Rung,
    Scorer,
    Tier,
    ladder_for_threshold,
)
from keyless.targeting.llm import LlmGrounding
from keyless.targeting.resolve import (
    Evidence,
    LlmScorer,
    RankedTarget,
    TargetRequest,
    dom_ref,
    resolve_targets,
)
from keyless.targeting.service import TargetingService

__all__ = [
    "KEYWORD_THRESHOLD",
    "LADDER",
    "Evidence",
    "LlmGrounding",
    "LlmScorer",
    "RankedTarget",
    "Rung",
    "Scorer",
    "TargetRequest",
    "TargetingService",
    "Tier",
    "dom_ref",
    "ladder_for_threshold",
    "resolve_targets",
]
