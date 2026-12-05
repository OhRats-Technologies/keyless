"""Live targeting service: capture evidence, resolve it, learn from picks.

This is the only place that touches a screen, an accessibility tree, a DOM
bridge or a model.  :func:`keyless.targeting.resolve.resolve_targets` stays a
pure function over the evidence this service gathers; clicking happens later,
in the routing executor.
"""

from __future__ import annotations

import logging
import threading
import zlib
from collections.abc import Sequence
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any

import numpy as np

from keyless.gaze.candidate_generator import CandidateGenerator
from keyless.gaze.candidates import Candidate, deduplicate, iou
from keyless.platform.base import DisplayLayout
from keyless.platform.linux.screen import ActiveWindowContext, monitor_at_point
from keyless.targeting.ladder import KEYWORD_THRESHOLD, Rung, Tier, ladder_for_threshold
from keyless.targeting.llm import LlmGrounding
from keyless.targeting.resolve import (
    Evidence,
    RankedTarget,
    TargetRequest,
    resolve_targets,
)
from keyless.vision.ui_detector import GazeROISnapshot, GazeUIDetector

logger = logging.getLogger(__name__)

#: Same top-N budget the old clicker used for a Set-of-Marks render.
_MAX_SOM_BOXES = 48


class TargetingService:
    """Gather one screen state and turn a spoken target into ranked candidates."""

    def __init__(
        self,
        detector: GazeUIDetector,
        *,
        dom_bridge: Any | None = None,
        desktop_atspi: Any | None = None,
        layout: DisplayLayout | None = None,
        crop: tuple[int, int] = (680, 480),
        llm: LlmGrounding | None = None,
        keyword_threshold: float = KEYWORD_THRESHOLD,
        pool: ThreadPoolExecutor | None = None,
    ) -> None:
        self.detector = detector
        self.dom_bridge = dom_bridge
        self.desktop_atspi = desktop_atspi
        self.layout = layout
        self.screen_w = int(layout.total_width if layout is not None else 1920)
        self.screen_h = int(layout.total_height if layout is not None else 1080)
        self.crop_w = int(crop[0])
        self.crop_h = int(crop[1])
        self.llm = llm
        self.ladder: tuple[Rung, ...] = ladder_for_threshold(keyword_threshold)
        self.generator = CandidateGenerator(ax_bridge=desktop_atspi, dom_bridge=dom_bridge)
        self._owns_pool = pool is None
        self._pool = pool if pool is not None else ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="targeting"
        )
        self._lock = threading.Lock()
        self._pending: Future[Evidence] | None = None

    # -- routing-facing queries (no side effects) --------------------------

    @property
    def screen_size(self) -> tuple[int, int]:
        return self.screen_w, self.screen_h

    def monitor_rect(self, gaze_x: float, gaze_y: float) -> tuple[int, int, int, int]:
        if self.layout is None:
            return 0, 0, self.screen_w, self.screen_h
        mon = monitor_at_point(self.layout, gaze_x, gaze_y)
        return mon.x, mon.y, mon.width, mon.height

    def active_window_context(self) -> ActiveWindowContext:
        return self.detector.capturer.get_active_window_context(
            self.screen_w, self.screen_h, desktop_atspi=self.desktop_atspi
        )

    def active_app_name(self) -> str:
        atspi = self.desktop_atspi
        if atspi is None or not getattr(atspi, "available", False):
            return ""
        try:
            return str(atspi.get_active_window_info()[0] or "")
        except Exception:
            return ""

    def active_window_rect(self) -> tuple[int, int] | None:
        try:
            rect = self.active_window_context().rect
        except Exception:
            return None
        return (int(rect[0]), int(rect[1])) if rect is not None else None

    def is_browser_focused(self) -> bool:
        """Return True when a browser is focused or the browser extension bridge is connected."""
        if self.dom_bridge is not None and bool(getattr(self.dom_bridge, "is_connected", False)):
            return True
        atspi = self.desktop_atspi
        if atspi is None or not getattr(atspi, "available", False):
            return True
        try:
            app_name, win_title = atspi.get_active_window_info()
        except Exception:
            return True
        if not app_name and not win_title:
            return True
        combined = f"{app_name} {win_title}".lower()
        return any(
            token in combined
            for token in (
                "browser", "chrome", "chromium", "firefox", "safari", "arc",
                "brave", "edge", "opera", "vivaldi", "zen", "orion",
            )
        )

    # -- lifecycle ---------------------------------------------------------

    def prewarm(self, gaze: tuple[float, float]) -> None:
        """Start capturing at speech onset so the crop reflects where the user looked."""
        future = self._pool.submit(self._gather, (float(gaze[0]), float(gaze[1])))
        with self._lock:
            self._pending = future

    def discard_pending(self) -> None:
        with self._lock:
            self._pending = None

    def capture_screenshot_png(self) -> bytes | None:
        """Capture the active monitor as PNG bytes for screenshot-only voice instructions."""
        try:
            import cv2

            _, full = self.detector.capturer.capture_rect_with_full(
                0, 0, self.screen_w, self.screen_h
            )
            if full is None or full.size == 0:
                return None
            h, w = full.shape[:2]
            if w > 1280:
                scale = 1280.0 / float(w)
                full = cv2.resize(full, (1280, max(1, int(h * scale))), interpolation=cv2.INTER_AREA)
            ok, buf = cv2.imencode(".png", full)
            return buf.tobytes() if ok else None
        except Exception:
            logger.debug("Screenshot capture for LLM intent failed", exc_info=True)
            return None

    def _try_fast_semantic_rungs(
        self, request: TargetRequest, gaze: tuple[float, float]
    ) -> list[RankedTarget]:
        """Try Tier-0 DOM and Tier-0.5 AX before taking a screenshot or running OCR."""
        fast_rungs = tuple(
            r for r in self.ladder if r.tier in (Tier.DOM, Tier.ACCESSIBILITY)
        )
        if not fast_rungs:
            return []
        has_ax = self.desktop_atspi is not None and bool(
            getattr(self.desktop_atspi, "available", False)
        )
        has_dom = self.dom_bridge is not None and bool(
            getattr(self.dom_bridge, "is_connected", False)
        )
        if not has_ax and not has_dom:
            return []
        mon = self.monitor_rect(gaze[0], gaze[1])
        window = self.active_window_context()
        browser = self.is_browser_focused()
        generation = self.generator.generate(
            (mon[0], mon[1]),
            window.app_id or window.title or "unknown",
            "fast-semantic",
            gaze=gaze,
            include_null=False,
        )
        cands = list(generation.candidates)
        if not browser:
            cands = [c for c in cands if c.source != "dom"]
        if not cands:
            return []
        ev = Evidence(
            candidates=tuple(_dedupe_by_source(cands)),
            snapshots=(),
            screen=self.screen_size,
            app=window.app_id,
        )
        hits = resolve_targets(request, gaze, ev, ladder=fast_rungs, llm=None)
        if hits:
            return hits
        s1 = getattr(self.llm, "_system1", None) if self.llm is not None else None
        if s1 is not None and getattr(s1, "available", False) and hasattr(s1, "select_ax"):
            ax_cands = [c for c in ev.candidates if c.source == "ax" and c.text.strip()]
            if ax_cands:
                import math
                from keyless.targeting.scoring import clean_query, similarity, spatial_relevance

                q_clean = clean_query(request.query)

                def _dist(c: Candidate) -> float:
                    x, y, w, h = c.bbox
                    return math.hypot(x + w / 2 - gaze[0], y + h / 2 - gaze[1])

                ranked_ax = sorted(
                    ax_cands,
                    key=lambda c: (
                        similarity(q_clean, c.text)
                        + spatial_relevance(_dist(c))
                        + (6.0 if c.role in ("page tab", "radio button") and c.bbox[1] < 100 else 0.0)
                    ),
                    reverse=True,
                )
                pairs = []
                for c in ranked_ax[:16]:
                    d_px = int(round(_dist(c)))
                    prox = f"{d_px}px, near cursor" if d_px <= 240 else f"{d_px}px away"
                    role_part = f"{c.role}, {prox}" if c.role else prox
                    pairs.append((c.id, f"{c.text.strip()} ({role_part})"))
                try:
                    picked = s1.select_ax(request.query, pairs, active_app=window.app_id)
                except Exception:
                    picked = None
                if picked is not None:
                    cid, conf = picked
                    matched = next((c for c in ax_cands if c.id == cid), None)
                    if matched is not None:
                        return [RankedTarget(matched, round(conf * 100.0, 1), Tier.ACCESSIBILITY)]
        return []

    def resolve(
        self,
        request: TargetRequest,
        gaze: tuple[float, float],
        *,
        has_live_gaze: bool = True,
    ) -> list[RankedTarget]:
        current = (float(gaze[0]), float(gaze[1]))
        fast_hits = self._try_fast_semantic_rungs(request, current)
        if fast_hits:
            self.discard_pending()
            return fast_hits
        evidence = self._take_evidence(current, has_live_gaze=has_live_gaze)
        ranked = resolve_targets(request, current, evidence, ladder=self.ladder, llm=self.llm)
        self._learn_icon(request.query, ranked, evidence)
        return ranked

    def warm_model(self) -> bool:
        return self.llm.warm() if self.llm is not None else False

    def save_icon(self, name: str, cx: int, cy: int) -> None:
        x0, y0 = max(0, cx - 22), max(0, cy - 22)
        if self.detector._capture_fn is not None:
            patch = self.detector._capture_fn(x0, y0, 44, 44)
        else:
            patch = self.detector.capturer.capture_rect(x0, y0, 44, 44)
        self.detector.icon_bank.save_icon_patch(name, patch)

    def close(self) -> None:
        with self._lock:
            self._pending = None
        if self._owns_pool:
            self._pool.shutdown(wait=False)
        self.detector.close()
        if self.desktop_atspi is not None and hasattr(self.desktop_atspi, "close"):
            self.desktop_atspi.close()

    # -- capture -----------------------------------------------------------

    def _take_evidence(
        self, gaze: tuple[float, float], *, has_live_gaze: bool = True
    ) -> Evidence:
        with self._lock:
            pending = self._pending
            self._pending = None
        if pending is not None and has_live_gaze:
            try:
                return pending.result(timeout=4.0)
            except Exception:
                logger.debug("prewarmed capture failed; capturing again", exc_info=True)
        return self._gather(gaze, has_live_gaze=has_live_gaze)

    def _gather(
        self, gaze: tuple[float, float], *, has_live_gaze: bool = True
    ) -> Evidence:
        window = self.active_window_context()
        browser = self.is_browser_focused()
        snapshots: list[GazeROISnapshot] = []
        cached_full: np.ndarray | None = None
        for width, height, origin in self._capture_specs(
            gaze, window, browser, has_live_gaze=has_live_gaze
        ):
            snapshot = self.detector.capture_and_annotate(
                gaze[0],
                gaze[1],
                self.screen_w,
                self.screen_h,
                crop_w=width,
                crop_h=height,
                crop_origin=origin,
                cached_full_bgr=cached_full,
                max_som_boxes=_MAX_SOM_BOXES,
            )
            if snapshot.full_desktop_bgr is not None:
                cached_full = snapshot.full_desktop_bgr
            snapshots.append(snapshot)

        screen_candidates: list[Candidate] = []
        for snapshot in snapshots:
            screen_candidates.extend(_screen_candidates(snapshot))

        mon = self.monitor_rect(gaze[0], gaze[1])
        generation = self.generator.generate(
            (mon[0], mon[1]),
            window.app_id or window.title or "unknown",
            str(zlib.crc32(snapshots[0].som_png_bytes) & 0xFFFFFFFF),
            gaze=gaze,
            include_null=False,
        )
        union = screen_candidates + list(generation.candidates)
        if not browser:
            union = [candidate for candidate in union if candidate.source != "dom"]
        return Evidence(
            candidates=tuple(_dedupe_by_source(union)),
            snapshots=tuple(snapshots),
            screen=self.screen_size,
            app=window.app_id,
        )

    def _capture_specs(
        self,
        gaze: tuple[float, float],
        window: ActiveWindowContext,
        browser: bool,
        *,
        has_live_gaze: bool = True,
    ) -> list[tuple[int, int, tuple[int, int] | None]]:
        """Crops to capture, most gaze-local first; full monitor when no gaze is active."""
        gx, gy = gaze
        mon_x, mon_y, mon_w, mon_h = self.monitor_rect(gx, gy)
        if not has_live_gaze:
            rect = window.rect
            if rect is not None and (rect[2], rect[3]) != (mon_w, mon_h):
                return [(rect[2], rect[3], (rect[0], rect[1])), (mon_w, mon_h, (mon_x, mon_y))]
            return [(mon_w, mon_h, (mon_x, mon_y))]
        rect = window.rect
        if not browser and rect is not None:
            inside = (
                rect[0] <= gx <= rect[0] + rect[2]
                and rect[1] <= gy <= rect[1] + rect[3]
            )
            if not inside:
                return [(mon_w, mon_h, (mon_x, mon_y))]
            first = (rect[2], rect[3], (rect[0], rect[1]))
        else:
            first = (self.crop_w, self.crop_h, None)
        if first == (mon_w, mon_h, (mon_x, mon_y)):
            return [first]
        return [first, (mon_w, mon_h, (mon_x, mon_y))]

    def _learn_icon(
        self, query: str, ranked: Sequence[RankedTarget], evidence: Evidence
    ) -> None:
        """A visual pick of an unlabeled icon is a training label for the icon bank."""
        if not ranked:
            return
        top = ranked[0]
        if top.tier is not Tier.VLM or top.candidate.text:
            return
        x, y, w, h = top.candidate.bbox
        if w > 80 or h > 80:
            return
        for snapshot in evidence.snapshots:
            box = next(
                (
                    b
                    for b in snapshot.boxes
                    if f"box-{b.mark_id}" == top.candidate.id
                    and (b.global_x1, b.global_y1) == (x, y)
                ),
                None,
            )
            if box is None:
                continue
            lx1 = max(0, box.global_x1 - snapshot.crop_x)
            ly1 = max(0, box.global_y1 - snapshot.crop_y)
            lx2 = min(snapshot.crop_w, box.global_x2 - snapshot.crop_x)
            ly2 = min(snapshot.crop_h, box.global_y2 - snapshot.crop_y)
            patch = snapshot.raw_bgr[ly1:ly2, lx1:lx2]
            if patch.size:
                self.detector.icon_bank.save_icon_patch(query, patch, app_id=evidence.app)
            return


def _screen_candidates(snapshot: GazeROISnapshot) -> list[Candidate]:
    out: list[Candidate] = []
    som_boxes: list[tuple[int, int, int, int]] = []
    for box in snapshot.boxes:
        bbox = (
            box.global_x1,
            box.global_y1,
            max(0, box.global_x2 - box.global_x1),
            max(0, box.global_y2 - box.global_y1),
        )
        som_boxes.append(bbox)
        out.append(
            Candidate(
                id=f"box-{box.mark_id}",
                bbox=bbox,
                role=box.kind,
                text=box.label,
                source="ocr" if box.label else "visual",
            )
        )
    for box in snapshot.all_text_boxes:
        bbox = (
            box.global_x1,
            box.global_y1,
            max(0, box.global_x2 - box.global_x1),
            max(0, box.global_y2 - box.global_y1),
        )
        if any(iou(bbox, kept) >= 0.5 for kept in som_boxes):
            continue
        out.append(
            Candidate(
                id=f"ocr-{bbox[0]}-{bbox[1]}",
                bbox=bbox,
                role=box.kind,
                text=box.label,
                source="ocr",
            )
        )
    return out


def _dedupe_by_source(candidates: Sequence[Candidate]) -> list[Candidate]:
    """Deduplicate overlapping boxes inside a source, never across sources.

    Cross-source duplicates are intentional: a DOM node and the OCR word that
    renders it are different evidence for different ladder rungs.
    """
    out: list[Candidate] = []
    for source in ("dom", "ax", "ocr", "visual"):
        group = [candidate for candidate in candidates if candidate.source == source]
        if group:
            out.extend(deduplicate(group))
    return out


__all__ = ["TargetingService"]
