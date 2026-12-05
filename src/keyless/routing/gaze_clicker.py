"""Gaze-foveated voice click resolution.

The clicker owns snapshot pre-warming and the tier ladder (Firefox DOM, desktop
accessibility, OCR, VLM). Pure scoring lives in ``grounding``; parsing lives in
``parsing``.
"""

from __future__ import annotations

import logging
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from typing import TYPE_CHECKING, Any

import numpy as np
import ollama

from keyless.platform.base import DisplayLayout
from keyless.ipc.firefox_bridge import DOMCandidate, FirefoxDOMBridge
from keyless.models.providers.base import Provider
from keyless.platform.linux.accessibility import LinuxDesktopAccessibilityBridge
from keyless.platform.linux.screen import monitor_at_point
from keyless.routing.commands import ClickIntent
from keyless.routing.grounding import keyword_match, vlm_som_grounding
from keyless.vision.ui_detector import GazeROISnapshot, GazeUIDetector

logger = logging.getLogger(__name__)


class GazeVLMClicker:
    """Orchestrates parallel gaze ROI capture, Tier-1 keyword match, and Tier-2 VLM."""

    def __init__(
        self,
        detector: GazeUIDetector,
        model_name: str = "gemma4:e4b",
        screen_w: int = 1920,
        screen_h: int = 1080,
        layout: DisplayLayout | None = None,
        crop_w: int = 680,
        crop_h: int = 480,
        keyword_threshold: float = 82.0,
        ollama_client: Any | None = None,
        vlm_provider: Provider | None = None,
        enable_vlm: bool = True,
        firefox_bridge: FirefoxDOMBridge | None = None,
        desktop_atspi: LinuxDesktopAccessibilityBridge | None = None,
    ) -> None:
        self.detector = detector
        self.model_name = model_name
        self.screen_w = int(layout.total_width if layout is not None else screen_w)
        self.screen_h = int(layout.total_height if layout is not None else screen_h)
        self.layout = layout
        self.crop_w = int(crop_w)
        self.crop_h = int(crop_h)
        self.keyword_threshold = float(keyword_threshold)
        self._ollama = ollama_client if ollama_client is not None else ollama
        self._vlm_provider = vlm_provider
        self.enable_vlm = bool(enable_vlm)
        self.firefox_bridge = firefox_bridge
        self.desktop_atspi = desktop_atspi

        self._pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="gaze-vlm")
        self._lock = threading.Lock()
        self._pending_snapshot: Future[GazeROISnapshot] | None = None
        self._pending_dom_future: Future[list[DOMCandidate]] | None = None
        self._pending_onset: tuple[float, float, np.ndarray | None] | None = None

    def warm_model_in_vram(self) -> bool:
        """Lock the VLM in GPU VRAM on startup with keep_alive=-1."""
        try:
            if self._vlm_provider is not None:
                self._vlm_provider.warm()
            else:
                self._ollama.chat(
                    model=self.model_name,
                    messages=[{"role": "user", "content": "ready"}],
                    keep_alive=-1,
                    think=False,
                    options={"num_predict": 1, "draft_num_predict": 0},
                )
            return True
        except Exception as exc:
            logger.warning("Failed to warm VLM '%s': %s", self.model_name, exc)
            return False

    def _monitor_rect(self, gaze_x: float, gaze_y: float) -> tuple[int, int, int, int]:
        if self.layout is None:
            return 0, 0, self.screen_w, self.screen_h
        mon = monitor_at_point(self.layout, gaze_x, gaze_y)
        return mon.x, mon.y, mon.width, mon.height

    def on_speech_start_prewarm(
        self,
        gaze_x: float,
        gaze_y: float,
        stereo_feat: np.ndarray | None = None,
    ) -> None:
        """Start DOM and ROI capture futures at speech onset.

        Speculative portal screenshots are intentionally skipped so speaking a
        non-click command never flashes the screen.
        """
        feat_copy = stereo_feat.copy() if stereo_feat is not None else None
        mon_x, mon_y, mon_w, mon_h = self._monitor_rect(gaze_x, gaze_y)
        with self._lock:
            self._pending_onset = (gaze_x, gaze_y, feat_copy)
            if self.firefox_bridge is not None and self.firefox_bridge.is_connected:
                self._pending_dom_future = self._pool.submit(
                    self.firefox_bridge.get_dom_candidates,
                    gaze_x,
                    gaze_y,
                    mon_x,
                    mon_y,
                    mon_w,
                    mon_h,
                )
            else:
                self._pending_dom_future = None
            if self.detector._capture_fn is not None:
                self._pending_snapshot = self._pool.submit(
                    self.detector.capture_and_annotate,
                    gaze_x,
                    gaze_y,
                    self.screen_w,
                    self.screen_h,
                    self.crop_w,
                    self.crop_h,
                    feat_copy,
                )
            else:
                self._pending_snapshot = None

    def clear_pending_snapshot(self) -> None:
        """Discard any unused pre-warmed snapshot or DOM candidate future."""
        with self._lock:
            self._pending_snapshot = None
            self._pending_dom_future = None
            self._pending_onset = None

    def _pop_pending_state(
        self,
    ) -> tuple[
        Future[GazeROISnapshot] | None,
        Future[list[DOMCandidate]] | None,
        tuple[float, float, np.ndarray | None] | None,
    ]:
        with self._lock:
            snap_fut = self._pending_snapshot
            dom_fut = self._pending_dom_future
            onset = self._pending_onset
            self._pending_snapshot = None
            self._pending_dom_future = None
            self._pending_onset = None
            return snap_fut, dom_fut, onset

    def _is_firefox_active(self) -> bool:
        """Check whether Firefox is the focused desktop window (fail-open if unknown)."""
        if self.desktop_atspi is None or not self.desktop_atspi.available:
            return True
        try:
            app_name, win_title = self.desktop_atspi.get_active_window_info()
        except Exception:
            return True
        if not app_name and not win_title:
            return True
        return "firefox" in app_name.lower() or "firefox" in win_title.lower()

    def resolve_voice_target(
        self,
        intent: ClickIntent,
        current_gaze_x: float,
        current_gaze_y: float,
        current_stereo_feat: np.ndarray | None = None,
    ) -> tuple[ClickIntent, tuple[int, int], str] | None:
        """Resolve an intent into ``(intent, (click_x, click_y), tier_used)``."""
        snap_fut, dom_fut, onset = self._pop_pending_state()
        win_ctx = self.detector.capturer.get_active_window_context(
            self.screen_w, self.screen_h, desktop_atspi=self.desktop_atspi
        )
        app_id = win_ctx.app_id
        firefox_active = self._is_firefox_active()

        dom_cands: list[DOMCandidate] = []
        if firefox_active and self.firefox_bridge is not None and self.firefox_bridge.is_connected:
            if dom_fut is not None:
                try:
                    dom_cands = dom_fut.result(timeout=0.45)
                except Exception:
                    dom_cands = []
            if not dom_cands:
                mon_x, mon_y, mon_w, mon_h = self._monitor_rect(
                    current_gaze_x, current_gaze_y
                )
                dom_cands = self.firefox_bridge.get_dom_candidates(
                    current_gaze_x, current_gaze_y, mon_x, mon_y, mon_w, mon_h
                )
            dom_match = self.firefox_bridge.match_voice_target_in_dom(
                intent.target_query,
                dom_cands,
                use_llm_fallback=False,
                llm_model=self.model_name,
            )
            if dom_match is not None:
                return self._finish_dom_match(intent, dom_match)

        if self.desktop_atspi is not None and self.desktop_atspi.available:
            atspi_action = "type" if intent.action == "type_into" else "click"
            atspi_res = self.desktop_atspi.match_and_execute(
                intent.target_query,
                gaze_x=current_gaze_x,
                gaze_y=current_gaze_y,
                action=atspi_action,
            )
            if atspi_res is not None:
                node, invoked = atspi_res
                if intent.action in ("right_click", "double_click"):
                    invoked = False
                label = node.name or node.description or node.role
                return (
                    intent,
                    (node.cx, node.cy),
                    f"Tier-0.5 Desktop AT-SPI ('{label}', invoked={invoked})",
                )

        window_rect = win_ctx.rect
        use_window_scope = (
            not firefox_active
            and window_rect is not None
            and window_rect[0] <= current_gaze_x <= window_rect[0] + window_rect[2]
            and window_rect[1] <= current_gaze_y <= window_rect[1] + window_rect[3]
        )
        single_pass_monitor = (
            not firefox_active
            and not use_window_scope
            and snap_fut is None
            and self.detector._capture_fn is None
        )

        if self.layout is not None:
            mon = monitor_at_point(self.layout, current_gaze_x, current_gaze_y)
            t3_x, t3_y, t3_w, t3_h = mon.x, mon.y, mon.width, mon.height
        else:
            t3_x, t3_y, t3_w, t3_h = 0, 0, self.screen_w, self.screen_h

        if snap_fut is not None:
            snapshot = snap_fut.result(timeout=4.0)
        elif use_window_scope and window_rect is not None:
            wx, wy, ww, wh = window_rect
            snapshot = self.detector.capture_and_annotate(
                current_gaze_x,
                current_gaze_y,
                self.screen_w,
                self.screen_h,
                crop_w=ww,
                crop_h=wh,
                stereo_feat=current_stereo_feat,
                crop_origin=(wx, wy),
                max_som_boxes=48,
            )
        elif single_pass_monitor:
            snapshot = self.detector.capture_and_annotate(
                current_gaze_x,
                current_gaze_y,
                self.screen_w,
                self.screen_h,
                crop_w=t3_w,
                crop_h=t3_h,
                stereo_feat=current_stereo_feat,
                crop_origin=(t3_x, t3_y),
                max_som_boxes=48,
            )
        else:
            snapshot = self.detector.capture_and_annotate(
                current_gaze_x,
                current_gaze_y,
                self.screen_w,
                self.screen_h,
                self.crop_w,
                self.crop_h,
                current_stereo_feat,
            )

        fast_box = keyword_match(
            intent.target_query,
            snapshot,
            threshold=self.keyword_threshold,
        )
        if fast_box is None:
            fast_box = keyword_match(
                intent.target_query,
                snapshot,
                threshold=self.keyword_threshold,
                search_all_text=True,
            )
        if fast_box is not None:
            target_xy = fast_box.center_xy
            if use_window_scope and app_id:
                return intent, target_xy, f"Tier-1 Window OCR ({app_id}: '{fast_box.label}')"
            if single_pass_monitor and app_id:
                return intent, target_xy, f"Tier-1 Monitor OCR ({app_id}: '{fast_box.label}')"
            return intent, target_xy, f"Tier-1 Keyword ('{fast_box.label}')"

        if self.firefox_bridge is not None and self.firefox_bridge.is_connected and dom_cands:
            dom_llm_match = self.firefox_bridge._llm_select_dom_candidate(
                intent.target_query, dom_cands[:25], llm_model=self.model_name
            )
            if dom_llm_match is not None:
                return self._finish_dom_match(intent, dom_llm_match)

        if single_pass_monitor:
            full_snap = snapshot
        else:
            full_snap = self.detector.capture_and_annotate(
                gaze_x=current_gaze_x,
                gaze_y=current_gaze_y,
                screen_w=self.screen_w,
                screen_h=self.screen_h,
                crop_w=t3_w,
                crop_h=t3_h,
                stereo_feat=None,
                crop_origin=(t3_x, t3_y),
                cached_full_bgr=snapshot.full_desktop_bgr,
                max_som_boxes=48,
            )
            fast_full = keyword_match(
                intent.target_query,
                full_snap,
                threshold=self.keyword_threshold,
                search_all_text=True,
            )
            if fast_full is not None:
                return intent, fast_full.center_xy, f"Tier-3 Fullscreen Keyword ('{fast_full.label}')"

        all_snap: GazeROISnapshot | None = None
        if (t3_w, t3_h) != (self.screen_w, self.screen_h):
            all_snap = self.detector.capture_and_annotate(
                gaze_x=current_gaze_x,
                gaze_y=current_gaze_y,
                screen_w=self.screen_w,
                screen_h=self.screen_h,
                crop_w=self.screen_w,
                crop_h=self.screen_h,
                stereo_feat=None,
                crop_origin=(0, 0),
                cached_full_bgr=full_snap.full_desktop_bgr,
                max_som_boxes=48,
            )
            fast_all = keyword_match(
                intent.target_query,
                all_snap,
                threshold=self.keyword_threshold,
                search_all_text=True,
            )
            if fast_all is not None:
                return intent, fast_all.center_xy, f"Tier-3 Desktop Keyword ('{fast_all.label}')"

        vlm_kwargs = {
            "model_name": self.model_name,
            "screen_w": self.screen_w,
            "screen_h": self.screen_h,
            "enable_vlm": self.enable_vlm,
            "provider": self._vlm_provider,
            "ollama_client": self._ollama,
            "detector": self.detector,
            "app_id": app_id,
        }
        vlm_xy = vlm_som_grounding(intent, snapshot, **vlm_kwargs)
        if vlm_xy is not None:
            return intent, vlm_xy, f"Tier-2 {self.model_name} Gaze-SoM"

        vlm_full = vlm_som_grounding(intent, full_snap, **vlm_kwargs)
        if vlm_full is not None:
            return intent, vlm_full, f"Tier-3 Fullscreen {self.model_name} SoM"

        if all_snap is not None:
            vlm_all = vlm_som_grounding(intent, all_snap, **vlm_kwargs)
            if vlm_all is not None:
                return intent, vlm_all, f"Tier-3 Desktop {self.model_name} SoM"

        return None

    def _finish_dom_match(
        self,
        intent: ClickIntent,
        dom_match: DOMCandidate,
    ) -> tuple[ClickIntent, tuple[int, int], str] | None:
        assert self.firefox_bridge is not None
        if intent.action == "right_click":
            clicked_xy: tuple[int, int] | None = (dom_match.screen_x, dom_match.screen_y)
            tier_label = (
                f"Tier-0 Firefox DOM Locate ('{dom_match.primary_label}' / "
                f"aliases={dom_match.aliases[:3]})"
            )
        else:
            clicked_xy = self.firefox_bridge.execute_dom_action(
                dom_id=dom_match.dom_id,
                action=intent.action,
                text=intent.text_to_type,
            )
            is_editable_target = dom_match.is_editable or dom_match.role in (
                "textbox",
                "searchbox",
                "combobox",
            ) or dom_match.tag in ("textarea", "input")
            prefix = (
                "Tier-0 Firefox DOM Focus"
                if (intent.action == "click" and is_editable_target)
                else "Tier-0 Firefox DOM"
            )
            tier_label = (
                f"{prefix} ('{dom_match.primary_label}' / "
                f"aliases={dom_match.aliases[:3]})"
            )
        if clicked_xy is None:
            return None
        return intent, clicked_xy, tier_label

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False)
        self.detector.close()
        if self.desktop_atspi is not None:
            self.desktop_atspi.close()
