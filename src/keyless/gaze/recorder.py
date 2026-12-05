"""Live session recorder for the gaze data flywheel.

Wires real interaction events (clicks, voice commands, optional gaze frames)
together with the unified :class:`~keyless.gaze.candidate_generator.CandidateGenerator`
and writes schema-v0 events through :class:`~keyless.gaze.collect.SessionCollector`.

Hard invariants (AGENTS.md):
- Never moves the real pointer or blocks voice-only startup.
- No model, no calibration, no legacy bias.
- Unsupported OS perception or click hooks degrade honestly without crashing.

Platform capture wiring lives in :mod:`keyless.gaze.live`; this module owns the
event construction so the recorded schema shape has one source.
"""

from __future__ import annotations

import hashlib
import logging
import threading
import time
from collections.abc import Callable, Mapping
from typing import Any

from keyless.gaze.candidate_generator import CandidateGenerator
from keyless.gaze.candidates import Candidate
from keyless.gaze.collect import SessionCollector
from keyless.gaze.live import (
    LinuxClickObserver,
    ScreenSnapshot,
    build_live_generator,
    build_live_screen_provider,
)
from keyless.gaze.metrics import bbox_contains
from keyless.gaze.schema import make_event

logger = logging.getLogger(__name__)

__all__ = [
    "LinuxClickObserver",
    "ScreenSnapshot",
    "SessionRecorder",
    "build_live_generator",
    "build_live_screen_provider",
]


def _encode_png(image_bgr: Any) -> bytes | None:
    if image_bgr is None:
        return None
    try:
        import cv2

        ok, buf = cv2.imencode(".png", image_bgr)
        if not ok:
            return None
        return bytes(buf.tobytes())
    except Exception:
        return None


def _snapshot_digest(snapshot: ScreenSnapshot, png_bytes: bytes | None) -> str:
    if snapshot.screenshot_hash:
        return snapshot.screenshot_hash
    if png_bytes is not None:
        return hashlib.sha256(png_bytes).hexdigest()
    if snapshot.image_bgr is not None and hasattr(snapshot.image_bgr, "tobytes"):
        return hashlib.sha256(snapshot.image_bgr.tobytes()).hexdigest()
    key = f"{snapshot.display_id}:{snapshot.app}:{snapshot.window_id}:{time.time_ns()}"
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def _match_clicked_candidate(
    candidates: list[Candidate],
    x: float,
    y: float,
) -> str | None:
    """Return the most specific candidate bbox containing ``(x, y)``, or None."""
    hits = [c for c in candidates if bbox_contains(c.bbox, x, y)]
    if not hits:
        return None
    # Prefer smallest non-zero area (most specific control), breaking ties by confidence.
    hits.sort(key=lambda c: (max(1, c.bbox[2] * c.bbox[3]), -c.confidence, c.id))
    return hits[0].id


class SessionRecorder:
    """Coordinates live screen candidate generation and schema-v0 recording."""

    def __init__(
        self,
        collector: SessionCollector,
        generator: CandidateGenerator,
        *,
        screen_provider: Callable[[], ScreenSnapshot | None] | None = None,
        frame_provider: Callable[[], Mapping[str, Any] | None] | None = None,
        save_screenshots: bool = False,
    ) -> None:
        self._collector = collector
        self._generator = generator
        self._screen_provider = screen_provider
        self._frame_provider = frame_provider
        self._save_screenshots = bool(save_screenshots)
        self._lock = threading.Lock()
        self._clicks = 0
        self._voice = 0
        self._frames = 0
        self._last_sources: dict[str, bool] = {}

    @property
    def session_dir(self):
        return self._collector.session_dir

    @property
    def session_id(self) -> str:
        return self._collector.session_id

    def record_click(
        self,
        x: float,
        y: float,
        *,
        kind: str = "click",
        accepted: bool | None = True,
        latency_ms: float | None = None,
        snapshot: ScreenSnapshot | None = None,
        gaze_pixel: tuple[float, float] | None = None,
    ) -> bool:
        """Capture candidates for the current screen and record a click event."""
        snap = snapshot
        if snap is None and self._screen_provider is not None:
            try:
                snap = self._screen_provider()
            except Exception:
                logger.debug("screen_provider failed during click recording", exc_info=True)
                snap = None
        if snap is None:
            snap = ScreenSnapshot()

        png_bytes = snap.png_bytes
        if png_bytes is None and self._save_screenshots and snap.image_bgr is not None:
            png_bytes = _encode_png(snap.image_bgr)

        screenshot_digest: str | None = None
        if self._save_screenshots and png_bytes is not None:
            screenshot_digest = self._collector.put_blob(png_bytes, "png")
        cache_digest = screenshot_digest or _snapshot_digest(snap, png_bytes)

        gen = self._generator.generate(
            snap.display_id,
            snap.window_id,
            cache_digest,
            gaze=(float(x), float(y)),
            image=snap.image_bgr,
            include_null=False,
        )

        target_id = _match_clicked_candidate(gen.candidates, x, y)
        screen_section: dict[str, Any] = {
            "display_id": int(snap.display_id),
            "app": str(snap.app or "unknown"),
            "window_id": snap.window_id,
            "candidates": [candidate.as_event_dict() for candidate in gen.candidates],
        }
        if screenshot_digest is not None:
            screen_section["screenshot"] = screenshot_digest

        interaction: dict[str, Any] = {
            "kind": str(kind),
            "mouse": [float(x), float(y)],
            "target": target_id,
            "voice": None,
            "accepted": accepted,
        }
        if latency_ms is not None:
            interaction["latency_ms"] = float(latency_ms)

        prediction: dict[str, Any] | None = None
        if gaze_pixel is not None:
            prediction = {
                "top": target_id,
                "p": 1.0 if target_id is not None else 0.0,
                "pixel": [float(gaze_pixel[0]), float(gaze_pixel[1])],
            }

        frame_section: Mapping[str, Any] | None = None
        if self._frame_provider is not None:
            try:
                frame_section = self._frame_provider()
            except Exception:
                logger.debug("frame_provider failed during click recording", exc_info=True)

        event = make_event(
            self._collector.session_id,
            frame=frame_section,
            screen=screen_section,
            prediction=prediction,
            interaction=interaction,
        )
        ok = self._collector.record(event)
        with self._lock:
            if ok:
                self._clicks += 1
            self._last_sources = dict(gen.sources)
        return ok

    def record_voice(
        self,
        transcript: str,
        *,
        target: str | None = None,
        mouse: tuple[float, float] | None = None,
        accepted: bool | None = None,
        latency_ms: float | None = None,
    ) -> bool:
        """Record a spoken command/confirmation event."""
        interaction: dict[str, Any] = {
            "kind": "voice",
            "mouse": [float(mouse[0]), float(mouse[1])] if mouse is not None else None,
            "target": target,
            "voice": str(transcript),
            "accepted": accepted,
        }
        if latency_ms is not None:
            interaction["latency_ms"] = float(latency_ms)
        event = make_event(self._collector.session_id, interaction=interaction)
        ok = self._collector.record(event)
        if ok:
            with self._lock:
                self._voice += 1
        return ok

    def record_gaze_frame(
        self,
        x: float,
        y: float,
        *,
        confidence: float = 1.0,
        features: list[float] | None = None,
    ) -> bool:
        """Record one gaze observation frame without modifying pointer state."""
        prediction: dict[str, Any] = {
            "p": max(0.0, min(1.0, float(confidence))),
            "pixel": [float(x), float(y)],
        }
        frame_section: dict[str, Any] | None = None
        if features is not None:
            frame_section = {"features": [float(v) for v in features]}
        event = make_event(
            self._collector.session_id,
            frame=frame_section,
            prediction=prediction,
        )
        ok = self._collector.record(event)
        if ok:
            with self._lock:
                self._frames += 1
        return ok

    def stats(self) -> dict[str, Any]:
        cstats = self._collector.stats()
        with self._lock:
            return {
                **cstats,
                "clicks": self._clicks,
                "voice": self._voice,
                "frames": self._frames,
                "sources": dict(self._last_sources),
            }

    def close(self) -> None:
        self._collector.close()
