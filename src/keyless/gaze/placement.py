"""Place displays physically from noisy gaze evidence, with no overlap.

Two consumers share this module:
- natural-click cold start (``infer_rig_from_clicks``), which reads coarse
  anatomical head/iris rays from the feature vector, and
- the display-mode helper's default layout, via ``place_displays``.

``solve_row``/``solve_chain`` in :mod:`keyless.gaze.layout_solver` make a
candidate left-to-right order feasible and optimal; this module only derives
angular estimates and turns them into ``DisplayPlane``s.
"""

from __future__ import annotations

import math
from dataclasses import replace
from typing import Any

import numpy as np

from keyless.gaze.displays import (
    DEFAULT_DISTANCE_MM,
    DEFAULT_HEIGHT_MM,
    DisplayPlane,
    DisplayRig,
    angles_from_ray,
)
from keyless.gaze.layout_solver import angular_half_width, os_rows, solve_chain, solve_row

DEFAULT_GAP_MM = 25.0
# Log-likelihood units (cost = sum w (x-c)^2 with w = 1/sigma^2): a different
# physical order must beat the OS order by this much before we believe it.
CLICK_SWAP_PENALTY = 12.0


def anatomical_ray_angles(feat: np.ndarray) -> tuple[float, float]:
    """Estimate rough 3D gaze ray (az_rad, el_rad) directly from anatomical head+iris features.

    Sign convention (matching ``keyless.vision.landmarks.FaceFeatureExtractor``):
    - In unflipped webcam/MediaPipe space, ``iris_dx > 0`` and ``yaw > 0`` mean
      the user is looking to the **user's LEFT** (screen ``-X``).
    - Negating horizontal terms converts to user-facing screen space where
      ``az > 0`` is **user's RIGHT** (screen ``+X``) and ``el > 0`` is **DOWN**
      (screen ``+Y``).
    """
    arr = np.asarray(feat, dtype=np.float64).reshape(-1)
    if arr.shape[0] >= 20:
        iris_dx = 0.25 * (float(arr[0]) + float(arr[2]) + float(arr[10]) + float(arr[12]))
        iris_dy = 0.25 * (float(arr[1]) + float(arr[3]) + float(arr[11]) + float(arr[13]))
        yaw = 0.5 * (float(arr[4]) + float(arr[14]))
        pitch = 0.5 * (float(arr[5]) + float(arr[15]))
    else:
        iris_dx = 0.5 * (float(arr[0]) + float(arr[2]))
        iris_dy = 0.5 * (float(arr[1]) + float(arr[3]))
        yaw = float(arr[4])
        pitch = float(arr[5])
    az = max(-1.25, min(1.25, -(0.85 * yaw + 0.55 * iris_dx)))
    el = max(-0.85, min(0.85, 0.85 * pitch + 0.45 * iris_dy))
    return az, el


def infer_rig_from_clicks(
    base_rig: DisplayRig,
    samples: list[tuple[np.ndarray, float, float]],
) -> tuple[DisplayRig, dict[str, Any]]:
    """Infer 3D physical monitor positions and angles from passive clicks.

    Each sample is ``(feature_vector, click_x_px, click_y_px)``. Uses anatomical
    head+iris ray directions paired with each monitor's EDID physical size to
    detect swapped monitors, physical gaps, vertical offsets, viewing distance,
    and inward yaw angle with zero manual configuration.
    """
    if not samples:
        return base_rig, {"inferred": False, "clicks_per_display": {}, "swapped": False}

    per_disp: dict[str, list[tuple[float, float, float, float]]] = {}
    for feat, cx, cy in samples:
        plane = base_rig.plane_for_pixel(cx, cy)
        u, v = plane.pixel_to_uv(cx, cy)
        az, el = anatomical_ray_angles(feat)
        per_disp.setdefault(plane.connector, []).append((u, v, az, el))

    new_planes: list[DisplayPlane | tuple[DisplayPlane, int, float, float, float]] = []
    clicks_per_display: dict[str, int] = {}

    for plane in base_rig.planes:
        rows = per_disp.get(plane.connector, [])
        n = len(rows)
        clicks_per_display[plane.connector] = n
        if n == 0:
            new_planes.append(plane)
            continue

        us = np.array([r[0] - 0.5 for r in rows], dtype=np.float64)
        vs = np.array([r[1] - 0.5 for r in rows], dtype=np.float64)
        azs = np.array([r[2] for r in rows], dtype=np.float64)
        els = np.array([r[3] for r in rows], dtype=np.float64)

        nom_dist = max(350.0, float(plane.cz_mm))
        nom_az_span = 2.0 * math.atan2(0.5 * plane.width_mm, nom_dist)
        nom_el_span = 2.0 * math.atan2(0.5 * plane.height_mm, nom_dist)

        # Estimate center azimuth & horizontal angular span
        if n >= 3 and float(np.std(us)) > 0.08:
            A = np.column_stack([np.ones(n), us])
            reg = np.diag([1e-6, 0.02])
            coef = np.linalg.solve(A.T @ A + reg, A.T @ azs)
            az_center = float(coef[0])
            az_span = max(0.25, min(1.35, float(coef[1])))
            # Infer physical viewing distance from EDID width_mm and angular span
            raw_dist = (0.5 * plane.width_mm) / max(0.08, math.tan(0.5 * az_span))
            raw_dist = max(350.0, min(1100.0, raw_dist))
            blend = min(1.0, n / 10.0)
            dist_mm = (1.0 - blend) * nom_dist + blend * raw_dist
        else:
            az_center = float(np.mean(azs - us * nom_az_span))
            dist_mm = nom_dist

        # Estimate center elevation
        if n >= 3 and float(np.std(vs)) > 0.08:
            B = np.column_stack([np.ones(n), vs])
            reg = np.diag([1e-6, 0.02])
            el_coef = np.linalg.solve(B.T @ B + reg, B.T @ els)
            el_center = float(el_coef[0])
        else:
            el_center = float(np.mean(els - vs * nom_el_span))

        az_center = max(-1.15, min(1.15, az_center))
        el_center = max(-0.65, min(0.65, el_center))
        dist_mm = max(450.0, min(850.0, dist_mm))

        new_planes.append((plane, n, az_center, el_center, dist_mm))

    # Subtract shared webcam mounting yaw/pitch offset so off-center webcams
    # don't push the entire multi-display rig to one side of the user.
    observed = [item for item in new_planes if not isinstance(item, DisplayPlane) and item[1] >= 2]
    if len(observed) >= 2:
        az_vals = [item[2] for item in observed]
        el_vals = [item[3] for item in observed]
        az_bias = 0.5 * (min(az_vals) + max(az_vals))
        el_bias = float(np.mean(el_vals))
    elif len(observed) == 1 and len(new_planes) == 1:
        az_bias = observed[0][2]
        el_bias = observed[0][3]
    else:
        az_bias = 0.0
        el_bias = 0.0

    estimates: dict[str, tuple[float, float, float]] = {}
    dists: list[float] = []
    for item in new_planes:
        if isinstance(item, DisplayPlane):
            continue
        plane, n, raw_az, raw_el, dist_mm = item
        # Anatomical-prior rays are coarse (~6 deg per click): weight = n / sigma^2.
        estimates[plane.connector] = (raw_az - az_bias, raw_el - el_bias, n / (0.10 ** 2))
        dists.append(dist_mm)
    distance = float(np.median(dists)) if dists else DEFAULT_DISTANCE_MM
    placed, place_meta = place_displays(
        base_rig, estimates, distance_mm=distance, swap_penalty=CLICK_SWAP_PENALTY
    )
    return placed, {
        "inferred": True,
        "clicks_per_display": clicks_per_display,
        "swapped": bool(place_meta["reordered"]),
        "order": place_meta["order"],
    }


def _facing_plane(src: DisplayPlane, az: float, el: float, distance_mm: float) -> DisplayPlane:
    """Place ``src`` with its centre at angles (az, el), facing the eye."""
    ce = math.cos(el)
    return replace(
        src,
        cx_mm=distance_mm * math.sin(az) * ce,
        cy_mm=distance_mm * math.sin(el),
        cz_mm=max(200.0, distance_mm * math.cos(az) * ce),
        yaw_deg=max(-75.0, min(75.0, math.degrees(az))),
        pitch_deg=max(-60.0, min(60.0, -math.degrees(el))),
    )


def place_displays(
    base_rig: DisplayRig,
    estimates: dict[str, tuple[float, float, float]],
    *,
    distance_mm: float = DEFAULT_DISTANCE_MM,
    gap_mm: float = 8.0,
    swap_penalty: float = CLICK_SWAP_PENALTY,
) -> tuple[DisplayRig, dict[str, Any]]:
    """Place displays from noisy angular centres with a no-overlap guarantee.

    ``estimates`` maps connector -> ``(az_rad, el_rad, weight)`` where weight is
    an inverse variance. Rows come from the OS layout; within a row, azimuth
    centres are projected onto the spaced-chain constraint set (see
    ``layout_solver``). Rows are then stacked on elevation the same way.
    Displays without evidence keep their OS-relative slot next to neighbours.
    """
    planes = list(base_rig.planes)
    n = len(planes)
    d = max(300.0, float(distance_mm))
    rects = [(p.x, p.y, p.width, p.height) for p in planes]
    hw = [angular_half_width(p.width_mm, d) for p in planes]
    hh = [angular_half_width(p.height_mm, d) for p in planes]
    gap = math.atan2(gap_mm, d)

    # Default angular targets from the OS-ordered flat layout (zero weight).
    flat = DisplayRig.from_layout(_LayoutShim(planes), distance_mm=d)
    default_ang = {}
    for p in flat.planes:
        default_ang[p.connector] = angles_from_ray(p.uv_to_3d(0.5, 0.5))

    az_t = [0.0] * n
    el_t = [0.0] * n
    w = [0.0] * n
    for i, p in enumerate(planes):
        est = estimates.get(p.connector)
        if est is not None and est[2] > 0.0:
            az_t[i], el_t[i], w[i] = float(est[0]), float(est[1]), float(est[2])
        else:
            az_t[i], el_t[i] = default_ang.get(p.connector, (0.0, 0.0))

    rows = os_rows(rects)
    az_out = list(az_t)
    reordered = False
    order_out: list[list[str]] = []
    for row in rows:
        sol = solve_row(
            [az_t[i] for i in row],
            [w[i] for i in row],
            [hw[i] for i in row],
            gap_min=gap,
            swap_penalty=swap_penalty,
        )
        for k, i in enumerate(row):
            az_out[i] = sol.centers[k]
        reordered = reordered or sol.reordered
        order_out.append([planes[row[k]].connector for k in sol.order])

    # Stack rows vertically (top to bottom in OS order) on elevation.
    el_out = list(el_t)
    if len(rows) >= 2:
        row_w = [sum(w[i] for i in row) for row in rows]
        row_t = [
            (sum(w[i] * el_t[i] for i in row) / rw) if rw > 0 else sum(el_t[i] for i in row) / len(row)
            for row, rw in zip(rows, row_w)
        ]
        row_h = [max(hh[i] for i in row) for row in rows]
        gaps_v = [row_h[k] + row_h[k + 1] + gap for k in range(len(rows) - 1)]
        solved = solve_chain(row_t, row_w, gaps_v)
        for row, t, s in zip(rows, row_t, solved):
            for i in row:
                el_out[i] = el_t[i] + (s - t)

    placed = [_facing_plane(p, az_out[i], el_out[i], d) for i, p in enumerate(planes)]
    return DisplayRig(placed), {"reordered": reordered, "order": order_out}


class _LayoutShim:
    """Adapter so ``DisplayRig.from_layout`` can rebuild a flat default rig."""

    def __init__(self, planes: list[DisplayPlane]) -> None:
        self.monitors = [_MonitorShim(p) for p in planes]
        self.total_width = max(p.x + p.width for p in planes)
        self.total_height = max(p.y + p.height for p in planes)


class _MonitorShim:
    def __init__(self, p: DisplayPlane) -> None:
        self.connector = p.connector
        self.x, self.y, self.width, self.height = p.x, p.y, p.width, p.height
        self.scale = p.scale
        self.is_primary = p.is_primary
        self.width_mm = p.width_mm
        self.height_mm = p.height_mm


__all__ = [
    "CLICK_SWAP_PENALTY",
    "DEFAULT_GAP_MM",
    "anatomical_ray_angles",
    "infer_rig_from_clicks",
    "place_displays",
]
