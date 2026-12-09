"""Contract: target resolution is an LLM-only ladder over DOM, AX, OCR, and VLM crops."""

from __future__ import annotations

from collections.abc import Sequence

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


class _StubLlmScorer:
    def __init__(self) -> None:
        self.calls: list[tuple[str, list[str]]] = []

    def select_candidate(
        self,
        request: TargetRequest,
        candidates: Sequence[Candidate],
        gaze: tuple[float, float],
        *,
        app: str = "",
    ) -> Candidate | None:
        self.calls.append((request.query, [c.id for c in candidates]))
        return candidates[0] if candidates else None

    def select_som(self, request: TargetRequest, snapshot: GazeROISnapshot) -> None:
        raise AssertionError("VLM SoM must not run when an earlier LLM rung hits")


def test_resolution_uses_llm_selection_and_prefers_earliest_rung() -> None:
    assert all(rung.sources <= set(SOURCE_PRIORITY) for rung in LADDER)
    assert LADDER[0].scorer is Scorer.LLM_SELECT
    assert LADDER[-1].scorer is Scorer.VLM_SOM

    dom = Candidate(id="dom-7", bbox=(100, 100, 120, 32), role="textbox", text="Ask Gemini", source="dom")
    ax = Candidate(id="ax-1", bbox=(100, 100, 80, 20), role="text", text="Ask Gemini", source="ax")
    ocr = Candidate(id="ocr-1", bbox=(100, 100, 80, 20), role="text", text="Ask Gemini", source="ocr")
    evidence = Evidence(candidates=(dom, ax, ocr))
    request = TargetRequest("click", "ask gemini")

    # Without an LLM scorer, no heuristic fallback runs
    assert resolve_targets(request, (110.0, 110.0), evidence, llm=None) == []

    scorer = _StubLlmScorer()
    first = resolve_targets(request, (110.0, 110.0), evidence, llm=scorer)
    second = resolve_targets(request, (110.0, 110.0), evidence, llm=scorer)

    assert first == second
    assert first and all(isinstance(target, RankedTarget) for target in first)
    assert {target.tier for target in first} == {Tier.DOM}
    assert dom_ref(first[0].candidate) == 7
