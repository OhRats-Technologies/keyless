"""Monocular (1-cam, 10D) and binocular (2-cam, 20D) gaze estimation.

Feature vector -> 3D gaze angles ``(az, el)`` via a Bayesian online learner,
then a ray-plane intersection with the physical ``DisplayRig``. Natural clicks
are gated labels (the mouse is a teacher); there is no dot grid, calibration
warm-up, or click-count switch.
"""

from __future__ import annotations

import math
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any

import numpy as np

from keyless.gaze.displays import DisplayRig
from keyless.gaze.learner import GazeLearner
from keyless.gaze.placement import infer_rig_from_clicks
from keyless.gaze.state_estimator import GazeKinematics, GazeStateEstimator
from keyless.vision.landmarks import CameraObservation, STEREO_FEATURE_DIM

FEATURE_DIM = 10
BINOCULAR_FEATURE_DIM = STEREO_FEATURE_DIM  # 20


def observation_to_frame_section(
    obs: CameraObservation,
    cam_id: str = "mono",
    obs2: CameraObservation | None = None,
    cam2_id: str | None = None,
) -> dict[str, Any]:
    """Convert one (monocular) or two (binocular) observations into a schema-v0 ``frame`` section."""
    if obs2 is not None:
        cams = [str(cam_id), str(cam2_id or "cam2")]
        feats = np.concatenate([obs.to_feature_vector(), obs2.to_feature_vector()])
        yaw = 0.5 * (float(obs.yaw) + float(obs2.yaw))
        pitch = 0.5 * (float(obs.pitch) + float(obs2.pitch))
        roll = 0.5 * (float(obs.roll) + float(obs2.roll))
    else:
        cams = [str(cam_id)]
        feats = obs.to_feature_vector()
        yaw = float(obs.yaw)
        pitch = float(obs.pitch)
        roll = float(obs.roll)
    return {
        "cams": cams,
        "head_pose": {"yaw": yaw, "pitch": pitch, "roll": roll},
        "features": [float(v) for v in feats.tolist()],
    }


@dataclass(frozen=True)
class MonocularPrediction:
    """One smoothed screen-space gaze prediction (monocular or binocular, multi-display)."""

    x: float
    y: float
    raw_x: float
    raw_y: float
    face_detected: bool
    blinking: bool
    samples: int
    using_ridge: bool
    timestamp_ns: int
    yaw: float = 0.0
    pitch: float = 0.0
    roll: float = 0.0
    mode: str = "monocular"
    skew_ms: float = 0.0
    display: str = ""
    in_gap: bool = False
    kinematics: str = "fixation"
    blinks_suppressed: int = 0
    outliers_suppressed: int = 0
    az: float = 0.0
    el: float = 0.0
    tx: float = 0.0
    ty: float = 0.0
    tz: float = 0.0
    blink_left: float = 0.0
    blink_right: float = 0.0


class MonocularGazeEstimator:
    """Linear gaze model with a Bayesian online learner and 3D ray-plane output.

    ``angles = [feat, 1] @ M`` where ``M`` is the posterior mean of
    ``GazeLearner``. The prior is a linear form of the anatomical cold-start
    prior; natural clicks are gated labels (see ``learner``).
    """

    def __init__(
        self,
        width: int,
        height: int,
        *,
        origin_x: int = 0,
        origin_y: int = 0,
        rig: DisplayRig | None = None,
        auto_rig: bool = True,
        feature_dim: int = FEATURE_DIM,
        min_clicks: int = 5,
        ridge_alpha: float = 1e-2,
        max_samples: int = 256,
        smooth: bool = True,
    ) -> None:
        if width <= 0 or height <= 0:
            raise ValueError("width and height must be positive")
        if min_clicks < 2:
            raise ValueError("min_clicks must be >= 2")
        if feature_dim not in (FEATURE_DIM, BINOCULAR_FEATURE_DIM):
            raise ValueError(f"feature_dim must be {FEATURE_DIM} or {BINOCULAR_FEATURE_DIM}")

        self.width = int(width)
        self.height = int(height)
        self.origin_x = int(origin_x)
        self.origin_y = int(origin_y)
        self.rig = rig or DisplayRig.from_single_rect(
            self.width, self.height, origin_x=self.origin_x, origin_y=self.origin_y
        )
        self._base_rig = self.rig
        self.auto_rig = bool(auto_rig)
        self._rig_meta: dict[str, Any] = {"inferred": False, "clicks_per_display": {}, "swapped": False}
        self.feature_dim = int(feature_dim)
        self.min_clicks = int(min_clicks)
        self.ridge_alpha = float(ridge_alpha)
        # Accepted click samples: (feat, click_x, click_y, t, weight)
        self._samples: deque[tuple[np.ndarray, float, float, float, float]] = deque(
            maxlen=max(min_clicks, int(max_samples))
        )
        self._state_est = GazeStateEstimator() if smooth else None
        self._lock = threading.Lock()
        self._last_display: str = self.rig.planes[0].connector
        self._last_in_gap: bool = False
        self._last_kinematics: str = GazeKinematics.FIXATION.value
        self._last_az: float = 0.0
        self._last_el: float = 0.0
        self.latency_ms: float = 80.0
        self.precision_deg: float = 1.0
        self.clicks_seen: int = 0
        self.clicks_ignored: int = 0
        self.learner = self._cold_start_learner()

    # --- priors ---------------------------------------------------------

    def _cold_start_learner(self) -> GazeLearner:
        """Linear form of the anatomical prior with wide uncertainty."""
        d = self.feature_dim
        min_az, max_az, min_el, max_el = self.rig.angular_bounds()
        az_mid, el_mid = 0.5 * (min_az + max_az), 0.5 * (min_el + max_el)
        az_half = max(0.15, 0.5 * (max_az - min_az))
        el_half = max(0.10, 0.5 * (max_el - min_el))
        M0 = np.zeros((d + 1, 2))
        if d == BINOCULAR_FEATURE_DIM:
            ix, iy, yaw, pitch = (0, 2, 10, 12), (1, 3, 11, 13), (4, 14), (5, 15)
        else:
            ix, iy, yaw, pitch = (0, 2), (1, 3), (4,), (5,)
        # Horizontal terms negated: +iris_dx / +yaw in camera space = user's left.
        for j in ix:
            M0[j, 0] = -0.9 * az_half * 2.2 / len(ix)
        for j in yaw:
            M0[j, 0] = -0.9 * az_half * 1.4 / len(yaw)
        for j in iy:
            M0[j, 1] = 0.9 * el_half * 2.6 / len(iy)
        for j in pitch:
            M0[j, 1] = 0.9 * el_half * 1.4 / len(pitch)
        M0[d, 0], M0[d, 1] = az_mid, el_mid
        P0 = np.eye(d + 1) * 0.5
        P0[d, d] = 0.3 ** 2
        return GazeLearner(M0=M0, P0=P0)

    # --- properties -----------------------------------------------------

    @property
    def blink_enter(self) -> float:
        return self._state_est.blink_enter if self._state_est is not None else 0.25

    @property
    def sample_count(self) -> int:
        with self._lock:
            return len(self._samples)

    @property
    def is_adapted(self) -> bool:
        with self._lock:
            return self.learner.n_updates > 0

    @property
    def last_display(self) -> str:
        with self._lock:
            return self._last_display

    @property
    def last_in_gap(self) -> bool:
        with self._lock:
            return self._last_in_gap

    @property
    def last_kinematics(self) -> str:
        with self._lock:
            return self._last_kinematics

    @property
    def last_angles(self) -> tuple[float, float]:
        with self._lock:
            return self._last_az, self._last_el

    @property
    def blinks_suppressed(self) -> int:
        return self._state_est.blinks_suppressed if self._state_est is not None else 0

    @property
    def outliers_suppressed(self) -> int:
        return self._state_est.outliers_suppressed if self._state_est is not None else 0

    @property
    def rig_meta(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._rig_meta)

    def set_rig(self, rig: DisplayRig, *, auto_rig: bool | None = None) -> None:
        """Update physical 3D display geometry and replay click labels on the new rig."""
        with self._lock:
            self.rig = rig
            self._base_rig = rig
            if auto_rig is not None:
                self.auto_rig = bool(auto_rig)
            self._replay_locked()

    def sample_points(self) -> list[list[float]]:
        """Return ``[[x, y], ...]`` of accepted click labels currently in the buffer."""
        with self._lock:
            return [[round(sx, 1), round(sy, 1)] for _, sx, sy, _, _ in self._samples]

    # --- learning -------------------------------------------------------

    def _click_target(self, x: float, y: float) -> tuple[tuple[float, float], float]:
        """Ray angles of a click and the angular area (sr) of its display."""
        az, el, conn, _u, _v = self.rig.pixel_to_ray_angles(x, y)
        plane = self.rig.plane_for_connector(conn) or self.rig.planes[0]
        dist = max(300.0, float(np.linalg.norm(plane.uv_to_3d(0.5, 0.5))))
        area = (plane.width_mm * plane.height_mm) / (dist * dist)
        return (az, el), area

    def _replay_locked(self) -> None:
        if self.auto_rig and len(self._samples) >= 2:
            pairs = [(f, sx, sy) for f, sx, sy, _, _ in self._samples]
            self.rig, self._rig_meta = infer_rig_from_clicks(self._base_rig, pairs)
        self.learner.reset()
        for feat, sx, sy, t, _w in self._samples:
            target, area = self._click_target(sx, sy)
            self.learner.observe(feat, target, area_sr=area, t=t, min_weight=0.0)

    def add_click(self, feat: np.ndarray, x: float, y: float, *, t: float | None = None) -> int:
        """Offer one (feature, click) pair; it becomes a label only if plausibly looked at."""
        arr = np.asarray(feat, dtype=np.float64).reshape(-1)
        if arr.shape[0] != self.feature_dim or not np.all(np.isfinite(arr)):
            raise ValueError(f"feature vector must be finite length {self.feature_dim}")
        now = time.monotonic() if t is None else float(t)
        with self._lock:
            self.clicks_seen += 1
            target, area = self._click_target(x, y)
            w = self.learner.observe(arr, target, area_sr=area, t=now)
            if w <= 0.0:
                self.clicks_ignored += 1
                return len(self._samples)
            self._samples.append((arr.copy(), float(x), float(y), now, w))
            if self.auto_rig and (
                len(self._samples) in (2, 3, 4, 6, 8) or len(self._samples) % 5 == 0
            ):
                self._replay_locked()
            return len(self._samples)

    def undo_last(self) -> int:
        """Reversibly remove the most recent accepted click label."""
        with self._lock:
            if self._samples:
                self._samples.pop()
                self._replay_locked()
            return len(self._samples)

    def reset(self) -> None:
        """Discard click labels and return to the cold-start prior."""
        with self._lock:
            self._samples.clear()
            self.learner.reset()
            if self._state_est is not None:
                self._state_est.reset()

    def angles(self, feat: np.ndarray) -> tuple[float, float]:
        """Unsmoothed model angles for one feature vector."""
        x = GazeLearner.augment(feat)
        with self._lock:
            a = x @ self.learner.M
        min_az, max_az, min_el, max_el = self.rig.angular_bounds()
        return (
            max(min_az - 0.25, min(max_az + 0.25, float(a[0]))),
            max(min_el - 0.25, min(max_el + 0.25, float(a[1]))),
        )

    def predict(
        self,
        feat: np.ndarray,
        *,
        t_sec: float | None = None,
        blink_level: float = 0.0,
        confidence: float = 1.0,
    ) -> tuple[float, float, float, float, bool]:
        """Return ``(smooth_x, smooth_y, raw_x, raw_y, adapted)`` via Kalman + ray-plane."""
        arr = np.asarray(feat, dtype=np.float64).reshape(-1)
        if arr.shape[0] != self.feature_dim:
            raise ValueError(f"feature vector must have length {self.feature_dim}")

        az, el = self.angles(arr)
        with self._lock:
            rig = self.rig
        adapted = self.is_adapted

        raw_hit = rig.ray_angles_to_pixel(az, el)
        raw_x, raw_y = raw_hit.x, raw_hit.y

        if self._state_est is not None:
            now = time.monotonic() if t_sec is None else float(t_sec)
            est = self._state_est.update(
                az, el, now, blink_level=blink_level, confidence=confidence
            )
            smooth_hit = rig.ray_angles_to_pixel(est.az, est.el)
            sx, sy = smooth_hit.x, smooth_hit.y
            kin = est.kinematics.value
            active_disp = smooth_hit.connector
            active_gap = smooth_hit.in_gap
            out_az, out_el = float(est.az), float(est.el)
        else:
            sx, sy = raw_x, raw_y
            kin = GazeKinematics.FIXATION.value
            active_disp = raw_hit.connector
            active_gap = raw_hit.in_gap
            out_az, out_el = az, el

        with self._lock:
            self._last_display = active_disp
            self._last_in_gap = active_gap
            self._last_kinematics = kin
            self._last_az = out_az
            self._last_el = out_el

        return sx, sy, raw_x, raw_y, adapted


__all__ = [
    "BINOCULAR_FEATURE_DIM",
    "FEATURE_DIM",
    "MonocularGazeEstimator",
    "MonocularPrediction",
    "observation_to_frame_section",
]
