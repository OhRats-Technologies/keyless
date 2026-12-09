"""Live webcam gaze publisher: features -> estimator -> shared-memory seam.

The publisher owns capture, the smoothing estimator, optional passive click
adaptation and the eye-cursor overlay. It publishes plain
``(x, y, flags, timestamp_ns)`` on ``SharedGazeWriter`` so the daemon, the
browser bridge and the web UI consume frames without knowing how the mapping
was obtained.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from collections.abc import Callable
from typing import Any

import numpy as np

from keyless.config.paths import AppPaths, current_paths
from keyless.config.schema import AppConfig
from keyless.gaze.clicks import ClickAdapter
from keyless.gaze.displays import DisplayRig
from keyless.gaze.estimator import (
    BINOCULAR_FEATURE_DIM,
    FEATURE_DIM,
    MonocularGazeEstimator,
    MonocularPrediction,
    observation_to_frame_section,
)
from keyless.gaze.channel import (
    FLAG_BLINKING,
    FLAG_DEV_MONITOR_BORDER,
    FLAG_FACE_DETECTED,
    SHM_NAME,
    FACE_SHM_NAME,
    SharedFaceWriter,
    SharedGazeWriter,
)
from keyless.platform.base import DisplayLayout, MonitorInfo
from keyless.vision.stereo_capture import StereoCapture

logger = logging.getLogger(__name__)

DISPLAY_MODES = ("all", "selected")


def restrict_layout_to_screen(layout: DisplayLayout, connector: str | None = None) -> DisplayLayout:
    """Return a layout containing one monitor, keeping its global pixel offsets.

    ``connector`` selects the monitor; empty or unknown falls back to the
    primary display. Global offsets are preserved so predictions, the native
    overlay, and click coordinates stay in desktop space. ``total_width`` and
    ``total_height`` become the tracked monitor's far edges.
    """
    if len(layout.monitors) <= 1:
        return layout
    only: MonitorInfo | None = None
    if connector:
        only = next((m for m in layout.monitors if m.connector == connector), None)
    if only is None:
        only = layout.primary
    return DisplayLayout(
        monitors=(only,),
        total_width=only.x + only.width,
        total_height=only.y + only.height,
        layout_mode=layout.layout_mode,
    )


def apply_display_mode(
    layout: DisplayLayout,
    mode: str | None,
    connector: str | None = None,
) -> DisplayLayout:
    """Apply the configured ``display_mode``/``display_connector`` pair."""
    if (mode or "all").lower() == "selected":
        return restrict_layout_to_screen(layout, connector)
    return layout


class MonocularGazePublisher:
    """Unified gaze publisher supporting monocular (10D) + binocular (20D) across N 3D displays."""

    def __init__(
        self,
        config: AppConfig | None = None,
        *,
        paths: AppPaths | None = None,
        camera_id: str | None = None,
        camera_mode: str | None = None,
        shm_name: str = SHM_NAME,
        min_clicks: int = 5,
        ridge_alpha: float = 1e-2,
        enable_click_adaptation: bool = True,
        publish_shm: bool = True,
        enable_overlay: bool | None = None,
        on_prediction: Callable[[MonocularPrediction], None] | None = None,
    ) -> None:
        from keyless.platform.router import get_display_layout

        self.paths = paths or current_paths()
        self.config = config or AppConfig.load(self.paths.settings_path)
        self.display_mode = (self.config.display_mode or "all").lower()
        self.display_connector = (self.config.display_connector or "").strip()
        self.layout = apply_display_mode(
            get_display_layout(), self.display_mode, self.display_connector
        )
        self.tracked_connector = self.layout.monitors[0].connector if self.layout.monitors else ""
        self.rig = DisplayRig.load(self.paths.config_dir / "display_rig.json", self.layout)
        self.camera_id = camera_id
        self.requested_mode = (camera_mode or self.config.camera_mode or "auto").lower()
        self.shm_name = shm_name
        self.min_clicks = int(min_clicks)
        self.ridge_alpha = float(ridge_alpha)
        self.enable_click_adaptation = bool(enable_click_adaptation)
        self.publish_shm = bool(publish_shm)
        self.enable_overlay = (
            bool(self.config.gaze_cursor_overlay)
            if enable_overlay is None
            else bool(enable_overlay)
        )
        self.dev_monitor_border = bool(self.config.dev_active_monitor_border)
        self.auto_rig = True
        self._on_prediction = on_prediction

        self.active_mode: str = "monocular"
        self.estimator = MonocularGazeEstimator(
            self.layout.total_width,
            self.layout.total_height,
            rig=self.rig,
            feature_dim=FEATURE_DIM,
            min_clicks=self.min_clicks,
            ridge_alpha=self.ridge_alpha,
        )

        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._capture: StereoCapture | None = None
        self._resolved_cams: list[str] = []
        self._writer: SharedGazeWriter | None = None
        self._face_writer: SharedFaceWriter | None = None
        self._overlay: Any = None

        self._latest_feat: np.ndarray | None = None
        self._latest_frame_dict: dict[str, Any] | None = None
        self._latest_obs_mono: float = 0.0
        self._latest_blinking: bool = False
        self._latest_pred: MonocularPrediction | None = None
        self._frames_read: int = 0
        self._faces_detected: int = 0
        self._measured_fps: float = 0.0
        self._frame_listeners: list[Callable[[float, np.ndarray, float, float, float], None]] = []
        self.click = ClickAdapter(lambda: self.estimator, persist_rig=self._persist_rig)

    def set_display_rig(self, rig: DisplayRig, *, auto_rig: bool = False) -> None:
        self.rig = rig
        self.auto_rig = bool(auto_rig)
        self.estimator.set_rig(rig, auto_rig=self.auto_rig)

    def set_dev_monitor_border(self, enabled: bool) -> None:
        self.dev_monitor_border = bool(enabled)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        from keyless.platform.router import current_host, resolve_camera_config

        self._stop.clear()
        if self.camera_id:
            resolved_mode, cam1, cam2 = "mono", self.camera_id, ""
        else:
            resolved_mode, cam1, cam2 = resolve_camera_config(
                self.requested_mode, self.config.cam1_by_id, self.config.cam2_by_id
            )
            if not cam1:
                raise RuntimeError("No webcam detected. Connect a camera and try again.")
            if self.requested_mode == "stereo" and not cam2:
                raise RuntimeError(
                    "Binocular (stereo) mode requested, but only one camera is connected."
                )

        is_binocular = resolved_mode == "stereo" and bool(cam2)
        self.active_mode = "binocular" if is_binocular else "monocular"
        self._resolved_cams = [cam1, cam2] if is_binocular else [cam1]
        feat_dim = BINOCULAR_FEATURE_DIM if is_binocular else FEATURE_DIM
        self.estimator = MonocularGazeEstimator(
            self.layout.total_width,
            self.layout.total_height,
            rig=self.rig,
            auto_rig=self.auto_rig,
            feature_dim=feat_dim,
            min_clicks=self.min_clicks,
            ridge_alpha=self.ridge_alpha,
        )

        backend = "opencv" if current_host() == "macos" else (
            "pipewire" if (not is_binocular and self.config.camera_backend == "pipewire") else "v4l2"
        )
        self._capture = StereoCapture(
            cam1_by_id=cam1,
            cam2_by_id=cam2 if is_binocular else None,
            mono=not is_binocular,
            width=self.config.frame_width,
            height=self.config.frame_height,
            fps=self.config.fps,
            cam1_exposure=self.config.cam1_exposure,
            cam1_gain=self.config.cam1_gain,
            cam2_exposure=self.config.cam2_exposure,
            cam2_gain=self.config.cam2_gain,
            extract_landmarks=True,
            use_gpu=self.config.use_gpu,
            keep_images=False,
            auto_exposure=self.config.cam_auto_exposure,
            capture_backend=backend,
        )
        self._capture.start()

        if self.publish_shm:
            self._writer = SharedGazeWriter(shm_name=self.shm_name)
            try:
                self._face_writer = SharedFaceWriter(shm_name=FACE_SHM_NAME)
            except Exception:
                self._face_writer = None

        if self.enable_overlay and self.publish_shm:
            self.start_overlay()

        if self.enable_click_adaptation:
            self.start_click_capture()

        self._thread = threading.Thread(
            target=self._loop, name="keyless-gaze-pub", daemon=True
        )
        self._thread.start()

    def start_overlay(self) -> None:
        """Eye cursor fed from the shm channel: Wayland reticle or the macOS cua cursor."""
        from keyless.platform.router import current_host

        if self._overlay is not None or self._writer is None:
            return
        host = current_host()
        try:
            if host == "linux":
                from keyless.platform.linux.gaze_overlay import LinuxGazeOverlay

                ov: Any = LinuxGazeOverlay(self.paths, shm_name=self.shm_name)
            elif host == "macos":
                from keyless.gaze.channel import FLAG_FACE_DETECTED, SharedGazeReader
                from keyless.platform.macos.gaze_cursor import MacGazeCursor

                ov = MacGazeCursor(
                    self.paths.cache_dir,
                    reader_factory=lambda: SharedGazeReader(self.shm_name),
                    face_flag=FLAG_FACE_DETECTED,
                )
            else:
                return
            if ov.start():
                self._overlay = ov
            else:
                logger.info("Eye cursor unavailable: %s", ov.error)
        except Exception as exc:
            logger.info("Eye cursor skipped: %s", exc)

    def stop_overlay(self) -> None:
        overlay, self._overlay = self._overlay, None
        if overlay is not None:
            overlay.stop()

    def start_click_capture(self) -> bool:
        """(Re)start the passive click listener; safe to call after a permission grant."""
        return self.click.start()

    @property
    def overlay_active(self) -> bool:
        return bool(self._overlay is not None and self._overlay.running)

    @property
    def click_capture_reason(self) -> str:
        return self.click.reason

    def on_click(self, x: float, y: float, *, t_click: float | None = None) -> bool:
        """Queue a physical click unless it lands on an untracked display."""
        if self.display_mode == "selected" and not self._click_inside_layout(x, y):
            # A click on an untracked display is not a label for the tracked one.
            return False
        return self.click.on_click(x, y, t_click=t_click)

    def pair_click_now(self, x: float, y: float, t_c: float) -> bool:
        return self.click.pair_now(x, y, t_c)

    def _click_inside_layout(self, x: float, y: float) -> bool:
        return any(
            m.x <= x < m.x + m.width and m.y <= y < m.y + m.height
            for m in self.layout.monitors
        )

    def _persist_rig(self, count: int) -> None:
        if not self.estimator.auto_rig:
            return
        self.rig = self.estimator.rig
        if count in (2, 4, 6, 10) or count % 10 == 0:
            try:
                self.rig.save(self.paths.config_dir / "display_rig.json")
            except OSError:
                logger.warning("Could not persist display rig", exc_info=True)

    def _layout_center(self) -> tuple[float, float]:
        mons = self.layout.monitors
        if not mons:
            return self.layout.total_width * 0.5, self.layout.total_height * 0.5
        left = min(m.x for m in mons)
        top = min(m.y for m in mons)
        right = max(m.x + m.width for m in mons)
        bottom = max(m.y + m.height for m in mons)
        return (left + right) * 0.5, (top + bottom) * 0.5

    def add_frame_listener(self, cb: Callable[[float, np.ndarray, float, float, float], None]) -> None:
        """Register ``cb(t_mono, feat, blink_level, confidence, distance_mm)`` per face frame."""
        with self._lock:
            self._frame_listeners.append(cb)

    def remove_frame_listener(self, cb: Callable[..., None]) -> None:
        with self._lock:
            if cb in self._frame_listeners:
                self._frame_listeners.remove(cb)

    def latest_frame_section(self, *, max_age_sec: float = 0.5) -> dict[str, Any] | None:
        """Return the latest schema-v0 ``frame`` dict for ``SessionRecorder``."""
        with self._lock:
            frame_dict = self._latest_frame_dict
            age = time.monotonic() - self._latest_obs_mono
        if frame_dict is None or age > max_age_sec:
            return None
        return dict(frame_dict)

    def latest_prediction(self) -> MonocularPrediction | None:
        with self._lock:
            return self._latest_pred

    def latest_pixel(self) -> tuple[float, float] | None:
        pred = self.latest_prediction()
        if pred is None or not pred.face_detected:
            return None
        return pred.x, pred.y

    def stats(self) -> dict[str, Any]:
        with self._lock:
            return {
                "mode": self.active_mode,
                "feature_dim": self.estimator.feature_dim,
                "cameras": list(self._resolved_cams),
                "camera": self._resolved_cams[0] if self._resolved_cams else "mono",
                "frames_read": self._frames_read,
                "faces_detected": self._faces_detected,
                "clicks_adapted": self.click.clicks_adapted,
                "samples": self.estimator.sample_count,
                "min_clicks": self.estimator.min_clicks,
                "using_ridge": self.estimator.is_adapted,
                "measured_fps": round(self._measured_fps, 1),
                "sample_points": self.estimator.sample_points(),
                "overlay_active": self.overlay_active,
                "kinematics": self.estimator.last_kinematics,
                "blinks_suppressed": self.estimator.blinks_suppressed,
                "outliers_suppressed": self.estimator.outliers_suppressed,
                "clicks_seen": self.estimator.clicks_seen,
                "click_capture": self.click.running,
                "clicks_captured": self.click.clicks_captured,
                "click_capture_reason": self.click_capture_reason,
                "clicks_ignored": self.estimator.clicks_ignored,
                "latency_ms": round(self.estimator.latency_ms),
            }

    def _loop(self) -> None:
        assert self._capture is not None
        last_seq = -1
        while not self._stop.is_set():
            pair = self._capture.read_pair(timeout_s=0.15)
            if pair is None:
                continue
            if pair.cam1.seq == last_seq:
                time.sleep(0.004)
                continue
            last_seq = pair.cam1.seq

            ts_ns = pair.cam1.timestamp_ns or time.monotonic_ns()
            t_sec = ts_ns / 1e9
            obs1 = pair.cam1.observation
            obs2 = None if self._capture.mono else pair.cam2.observation
            skew_ms = 0.0 if self._capture.mono else float(pair.skew_ms)

            with self._lock:
                self._frames_read += 1
                self._measured_fps = float(pair.cam1.measured_fps)

            if self.active_mode == "binocular":
                if obs1 is None or obs2 is None:
                    self._publish_no_face(ts_ns, skew_ms)
                    continue
                feat = np.concatenate([obs1.to_feature_vector(), obs2.to_feature_vector()])
                blink_level = float(max(obs1.max_blink, obs2.max_blink))
                confidence = float(min(obs1.confidence_a, obs1.confidence_b, obs2.confidence_a, obs2.confidence_b))
                yaw = 0.5 * (float(obs1.yaw) + float(obs2.yaw))
                pitch = 0.5 * (float(obs1.pitch) + float(obs2.pitch))
                roll = 0.5 * (float(obs1.roll) + float(obs2.roll))
                tx = 0.5 * (float(obs1.tx) + float(obs2.tx))
                ty = 0.5 * (float(obs1.ty) + float(obs2.ty))
                tz = 0.5 * (float(obs1.tz) + float(obs2.tz))
                blink_left = max(float(obs1.blink_left), float(obs2.blink_left))
                blink_right = max(float(obs1.blink_right), float(obs2.blink_right))
                frame_dict = observation_to_frame_section(
                    obs1, self._resolved_cams[0], obs2, self._resolved_cams[1]
                )
            else:
                if obs1 is None:
                    self._publish_no_face(ts_ns, 0.0)
                    continue
                feat = obs1.to_feature_vector()
                blink_level = float(obs1.max_blink)
                confidence = float(min(obs1.confidence_a, obs1.confidence_b))
                yaw = float(obs1.yaw)
                pitch = float(obs1.pitch)
                roll = float(obs1.roll)
                tx = float(obs1.tx)
                ty = float(obs1.ty)
                tz = float(obs1.tz)
                blink_left = float(obs1.blink_left)
                blink_right = float(obs1.blink_right)
                frame_dict = observation_to_frame_section(obs1, self._resolved_cams[0])

            sx, sy, rx, ry, using_ridge = self.estimator.predict(
                feat, t_sec=t_sec, blink_level=blink_level, confidence=confidence
            )
            kin = self.estimator.last_kinematics
            blinking = blink_level >= self.estimator.blink_enter or kin in ("blink_hold", "recovery")
            flags = FLAG_FACE_DETECTED | (FLAG_BLINKING if blinking else 0) | (FLAG_DEV_MONITOR_BORDER if self.dev_monitor_border else 0)
            pred = MonocularPrediction(
                x=sx,
                y=sy,
                raw_x=rx,
                raw_y=ry,
                face_detected=True,
                blinking=blinking,
                samples=self.estimator.sample_count,
                using_ridge=using_ridge,
                timestamp_ns=ts_ns,
                yaw=yaw,
                pitch=pitch,
                roll=roll,
                mode=self.active_mode,
                skew_ms=skew_ms,
                display=self.estimator.last_display,
                in_gap=self.estimator.last_in_gap,
                kinematics=kin,
                blinks_suppressed=self.estimator.blinks_suppressed,
                outliers_suppressed=self.estimator.outliers_suppressed,
                az=self.estimator.last_angles[0],
                el=self.estimator.last_angles[1],
                tx=tx,
                ty=ty,
                tz=tz,
                blink_left=blink_left,
                blink_right=blink_right,
            )
            now_mono = time.monotonic()
            with self._lock:
                self.click.observe_frame(now_mono, feat, blinking)
                listeners = list(self._frame_listeners)
            for cb in listeners:
                try:
                    cb(t_sec, feat, blink_level, confidence, abs(tz) * 1000.0)
                except Exception:
                    logger.debug("frame listener failed", exc_info=True)
            with self._lock:
                self._latest_feat = feat
                self._latest_frame_dict = frame_dict
                self._latest_obs_mono = time.monotonic()
                self._latest_blinking = blinking
                self._latest_pred = pred
                self._faces_detected += 1

            if self._writer is not None:
                self._writer.write(sx, sy, flags, timestamp_ns=ts_ns)
            if self._face_writer is not None:
                self._face_writer.write(
                    math.degrees(yaw),
                    math.degrees(pitch),
                    math.degrees(roll),
                    blink_left,
                    blink_right,
                    flags,
                    timestamp_ns=ts_ns,
                )
            if self._on_prediction is not None:
                try:
                    self._on_prediction(pred)
                except Exception:
                    logger.debug("on_prediction callback failed", exc_info=True)

    def _publish_no_face(self, ts_ns: int, skew_ms: float) -> None:
        cx, cy = self._layout_center()
        pred = MonocularPrediction(
            x=cx,
            y=cy,
            raw_x=cx,
            raw_y=cy,
            face_detected=False,
            blinking=False,
            samples=self.estimator.sample_count,
            using_ridge=self.estimator.is_adapted,
            timestamp_ns=ts_ns,
            mode=self.active_mode,
            skew_ms=skew_ms,
            display=self.estimator.last_display,
            in_gap=False,
        )
        with self._lock:
            self._latest_pred = pred
        if self._writer is not None:
            self._writer.write(pred.x, pred.y, 0, timestamp_ns=ts_ns)
        if self._face_writer is not None:
            self._face_writer.write(0.0, 0.0, 0.0, 0.0, 0.0, 0, timestamp_ns=ts_ns)

    def run(self, duration_sec: float | None = None) -> dict[str, Any]:
        """Start the publisher and block until ``duration_sec`` elapses or Ctrl+C."""
        self.start()
        started = time.monotonic()
        try:
            while not self._stop.is_set():
                if duration_sec is not None and (time.monotonic() - started) >= duration_sec:
                    break
                time.sleep(0.05)
        except KeyboardInterrupt:
            pass
        finally:
            self.stop()
        return self.stats()

    def stop(self) -> None:
        self._stop.set()
        try:
            self.stop_overlay()
        except Exception:
            logger.warning("Eye cursor did not stop cleanly", exc_info=True)
        self.click.stop()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        self._thread = None
        if self._capture is not None:
            try:
                self._capture.close()
            except Exception:
                pass
            self._capture = None
        if self._writer is not None:
            try:
                self._writer.close()
            except Exception:
                pass
            self._writer = None
        if self._face_writer is not None:
            try:
                self._face_writer.close()
            except Exception:
                pass
            self._face_writer = None


__all__ = [
    "DISPLAY_MODES",
    "MonocularGazePublisher",
    "apply_display_mode",
    "restrict_layout_to_screen",
]
