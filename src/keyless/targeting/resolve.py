"""Pure LLM-only target resolution: ``(request, gaze, evidence, llm) -> ranked targets``.

All keyword/fuzzy heuristic matching is removed. Every rung delegates selection to
the injected LLM/VLM scorer (``select_candidate`` over DOM/AX/OCR elements or
``select_som`` / ``locate_box`` over screenshot crops).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, Sequence

from keyless.gaze.candidates import NULL_CANDIDATE_ID, Candidate
from keyless.targeting.ladder import LADDER, Rung, Scorer, Tier
from keyless.vision.ui_detector import GazeROISnapshot


@dataclass(frozen=True)
class TargetRequest:
    """One natural-language target request, independent of the routing command union."""

    action: str
    query: str


@dataclass(frozen=True)
class Evidence:
    """Everything one capture produced: the candidate union and its crops."""

    candidates: tuple[Candidate, ...]
    snapshots: tuple[GazeROISnapshot, ...] = ()
    screen: tuple[int, int] = (1920, 1080)
    app: str = ""


@dataclass(frozen=True)
class RankedTarget:
    """One LLM-selected target. ``point`` overrides the candidate centre when set."""

    candidate: Candidate
    score: float
    tier: Tier
    point: tuple[int, int] | None = None

    @property
    def center(self) -> tuple[int, int]:
        if self.point is not None:
            return self.point
        x, y, w, h = self.candidate.bbox
        return x + w // 2, y + h // 2


class LlmScorer(Protocol):
    """LLM/VLM target selector over candidate lists and screenshot crops."""

    def select_candidate(
        self,
        request: TargetRequest,
        candidates: Sequence[Candidate],
        gaze: tuple[float, float],
        *,
        app: str = "",
    ) -> Candidate | None: ...

    def select_som(
        self, request: TargetRequest, snapshot: GazeROISnapshot
    ) -> tuple[int, int, int] | None: ...


def dom_ref(candidate: Candidate) -> int | None:
    """The DOM element id a ``source="dom"`` candidate carries, if any."""
    if candidate.source != "dom" or not candidate.id.startswith("dom-"):
        return None
    try:
        return int(candidate.id[4:])
    except ValueError:
        return None


def resolve_targets(
    request: TargetRequest,
    gaze: tuple[float, float],
    evidence: Evidence,
    *,
    ladder: Sequence[Rung] = LADDER,
    llm: LlmScorer | None = None,
) -> list[RankedTarget]:
    """Walk the LLM-only ladder; return the ranked targets of the first rung that hits."""
    if llm is None:
        return []
    for rung in ladder:
        targets = _run_rung(rung, request, gaze, evidence, llm)
        if targets:
            return targets
    return []


def _run_rung(
    rung: Rung,
    request: TargetRequest,
    gaze: tuple[float, float],
    evidence: Evidence,
    llm: LlmScorer,
) -> list[RankedTarget]:
    if rung.scorer is Scorer.LLM_SELECT:
        pool = _pool(evidence.candidates, rung)
        if not pool or not hasattr(llm, "select_candidate"):
            return []
        picked = llm.select_candidate(request, pool, gaze, app=evidence.app)
        if picked is None:
            return []
        return [RankedTarget(picked, 100.0, rung.tier)]

    if rung.scorer is Scorer.VLM_SOM:
        if getattr(llm, "has_box_grounder", False) and hasattr(llm, "locate_box"):
            for snapshot in evidence.snapshots:
                found_box = llm.locate_box(request, snapshot)  # type: ignore[attr-defined]
                if found_box is None:
                    continue
                x1, y1, x2, y2, conf = found_box
                cx = max(0, min(evidence.screen[0] - 1, (x1 + x2) // 2))
                cy = max(0, min(evidence.screen[1] - 1, (y1 + y2) // 2))
                candidate = Candidate(
                    id=f"d1-{x1}-{y1}",
                    bbox=(x1, y1, max(1, x2 - x1), max(1, y2 - y1)),
                    role="visual",
                    text=request.query,
                    source="visual",
                    confidence=conf,
                )
                return [RankedTarget(candidate, round(conf * 100.0, 1), rung.tier, (cx, cy))]
            return []

        for snapshot in evidence.snapshots:
            selection = llm.select_som(request, snapshot)
            if selection is None:
                continue
            target = _som_target(selection, snapshot, rung.tier, evidence.screen)
            if target is not None:
                return [target]
        return []

    return []


def _pool(candidates: Sequence[Candidate], rung: Rung) -> list[Candidate]:
    return [
        candidate
        for candidate in candidates
        if candidate.source in rung.sources and candidate.id != NULL_CANDIDATE_ID
    ]


def _som_target(
    selection: tuple[int, int, int],
    snapshot: GazeROISnapshot,
    tier: Tier,
    screen: tuple[int, int],
) -> RankedTarget | None:
    mark_id, offset_dx, offset_dy = selection
    box = next((b for b in snapshot.boxes if b.mark_id == mark_id), None)
    if box is None:
        return None
    x1, y1, x2, y2 = box.global_x1, box.global_y1, box.global_x2, box.global_y2
    candidate = Candidate(
        id=f"box-{mark_id}",
        bbox=(x1, y1, max(0, x2 - x1), max(0, y2 - y1)),
        role=box.kind,
        text=box.label,
        source="ocr" if box.label else "visual",
    )
    cx, cy = box.center_xy
    point = (
        max(0, min(screen[0] - 1, cx + offset_dx)),
        max(0, min(screen[1] - 1, cy + offset_dy)),
    )
    return RankedTarget(candidate, 100.0, tier, point)


__all__ = [
    "Evidence",
    "LlmScorer",
    "RankedTarget",
    "TargetRequest",
    "dom_ref",
    "resolve_targets",
]
