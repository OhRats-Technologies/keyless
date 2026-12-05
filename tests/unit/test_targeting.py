"""Contract: target resolution is a pure, ladder-ordered function.

Types cannot express "the cheap rungs gate the expensive one" or "the ladder
covers every canonical source", so this one test pins both.
"""

from __future__ import annotations

from keyless.gaze.candidates import SOURCE_PRIORITY, Candidate
from keyless.targeting import (
    LADDER,
    Evidence,
    RankedTarget,
    Scorer,
    TargetRequest,
    Tier,
    dom_ref,
    resolve_targets,
)
from keyless.vision.ui_detector import GazeROISnapshot


class _ExplodingVlm:
    def select_som(self, request: TargetRequest, snapshot: GazeROISnapshot) -> None:
        raise AssertionError("the vision model must not run when a keyword rung hits")


def test_resolution_is_pure_and_prefers_the_earliest_rung() -> None:
    assert all(rung.sources <= set(SOURCE_PRIORITY) for rung in LADDER)
    assert LADDER[-1].scorer is Scorer.VLM_SOM

    dom = Candidate(id="dom-7", bbox=(100, 100, 120, 32), role="textbox", text="Ask Gemini", source="dom")
    ax = Candidate(id="ax-1", bbox=(100, 100, 80, 20), role="text", text="Ask Gemini", source="ax")
    ocr = Candidate(id="ocr-1", bbox=(100, 100, 80, 20), role="text", text="Ask Gemini", source="ocr")
    evidence = Evidence(candidates=(dom, ax, ocr))
    request = TargetRequest("click", "ask gemini")

    first = resolve_targets(request, (110.0, 110.0), evidence, llm=_ExplodingVlm())
    second = resolve_targets(request, (110.0, 110.0), evidence, llm=_ExplodingVlm())

    assert first == second
    assert first and all(isinstance(target, RankedTarget) for target in first)
    assert {target.tier for target in first} == {Tier.DOM}
    assert dom_ref(first[0].candidate) == 7
