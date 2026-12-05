"""Live gaze control: publisher lifecycle, status/stream snapshots, overlay."""

from __future__ import annotations

import logging
import time
from dataclasses import asdict
from typing import Any

from keyless.config.schema import AppConfig

logger = logging.getLogger(__name__)

_CACHE_TTL_S = 5.0


class GazeMixin:
    def _refresh_hw_cache(self) -> tuple[Any, list[dict[str, Any]], Any]:
        now = time.monotonic()
        if self._cached_env is not None and (now - self._cache_ts) < _CACHE_TTL_S:
            return self._cached_env, self._cached_cameras, self._cached_layout
        from keyless.gaze.curate import probe_lab_environment

        env = probe_lab_environment()
        cameras: list[dict[str, Any]] = []
        try:
            from keyless.platform.router import list_cameras

            cameras = [{"id": c.id, "name": c.name, "path": c.path} for c in list_cameras()]
        except Exception:
            pass
        layout = None
        try:
            from keyless.platform.router import get_display_layout

            layout = get_display_layout()
        except Exception:
            pass
        self._cached_env = env
        self._cached_cameras = cameras
        self._cached_layout = layout
        self._cache_ts = now
        return env, cameras, layout

    def gaze_status(self) -> dict[str, Any]:
        with self._lock:
            pub = self._publisher
            rec = self._recorder
            last_err = self._last_error

        env, cameras, layout = self._refresh_hw_cache()
        running = pub is not None
        pred = pub.latest_prediction() if pub is not None else None
        stats = pub.stats() if pub is not None else None

        # Hardware layout, not the tracked subset: the UI needs the full screen
        # list so it can switch display_mode back to "all".
        display_mode = getattr(pub, "display_mode", None) if pub is not None else None
        display_connector = ""
        if display_mode == "selected":
            display_connector = getattr(pub, "tracked_connector", "") or ""
        if display_mode is None:
            try:
                cfg = AppConfig.load(self.paths.settings_path)
                display_mode = (cfg.display_mode or "all").lower()
                if display_mode == "selected":
                    display_connector = (cfg.display_connector or "").strip()
            except Exception:
                display_mode = "all"
                display_connector = ""

        monitors = []
        if layout is not None:
            monitors = [
                {
                    "connector": m.connector,
                    "x": m.x,
                    "y": m.y,
                    "width": m.width,
                    "height": m.height,
                    "scale": m.scale,
                    "is_primary": m.is_primary,
                }
                for m in layout.monitors
            ]

        return {
            "running": running,
            "mode": pub.active_mode if pub is not None else ("binocular" if len(cameras) >= 2 else "monocular"),
            "display_mode": display_mode,
            "display_connector": display_connector,
            "available_cameras": cameras,
            "recording": rec is not None,
            "recording_session_id": rec.session_id if rec is not None else None,
            "recording_stats": rec.stats() if rec is not None else None,
            "display": {
                "width": layout.total_width if layout is not None else 1920,
                "height": layout.total_height if layout is not None else 1080,
                "monitors": monitors,
            },
            "prediction": asdict(pred) if pred is not None else None,
            "stats": stats,
            "rig": self.get_display_rig(),
            "rig_version": self._rig_version + (stats["samples"] if stats else 0),
            "overlay_active": bool(pub is not None and getattr(pub, "overlay_active", False)),
            "environment": asdict(env),
            "manual_input_command": self.manual_input_command(),
            "last_error": last_err,
        }

    def gaze_stream_tick(self, last_rig_ver: int = -1) -> tuple[dict[str, Any], int]:
        """Ultra-lightweight zero-I/O frame snapshot for 30 Hz SSE streaming."""
        with self._lock:
            pub = self._publisher
            rec = self._recorder
            rig_v_base = self._rig_version

        if pub is None:
            return {
                "running": False,
                "recording": rec is not None,
                "overlay_active": False,
                "prediction": None,
            }, last_rig_ver

        pred = pub.latest_prediction()
        st = pub.stats()
        rig_ver = rig_v_base + int(st.get("samples", 0))
        compact_stats = {
            "mode": st.get("mode", "monocular"),
            "feature_dim": st.get("feature_dim", 10),
            "frames_read": st.get("frames_read", 0),
            "faces_detected": st.get("faces_detected", 0),
            "clicks_adapted": st.get("clicks_adapted", 0),
            "samples": st.get("samples", 0),
            "min_clicks": st.get("min_clicks", 5),
            "using_ridge": st.get("using_ridge", False),
            "measured_fps": st.get("measured_fps", 0.0),
            "blinks_suppressed": st.get("blinks_suppressed", 0),
            "outliers_suppressed": st.get("outliers_suppressed", 0),
            "clicks_ignored": st.get("clicks_ignored", 0),
            "latency_ms": st.get("latency_ms"),
            "profile": st.get("profile"),
            "calibrating": st.get("calibrating", False),
        }
        payload: dict[str, Any] = {
            "running": True,
            "mode": pub.active_mode,
            "recording": rec is not None,
            "overlay_active": bool(getattr(pub, "overlay_active", False)),
            "prediction": asdict(pred) if pred is not None else None,
            "stats": compact_stats,
        }
        if rig_ver != last_rig_ver:
            payload["rig"] = self.get_display_rig()
            payload["sample_points"] = st.get("sample_points", [])
        return payload, rig_ver

    def start_gaze(
        self,
        *,
        camera_mode: str = "auto",
        min_clicks: int = 5,
        ridge_alpha: float = 0.01,
        adapt_clicks: bool = True,
    ) -> dict[str, Any]:
        from keyless.gaze.monocular import MonocularGazePublisher

        with self._lock:
            if self._publisher is not None:
                return self.gaze_status()

        cfg = AppConfig.load(self.paths.settings_path)
        pub = MonocularGazePublisher(
            cfg,
            camera_mode=camera_mode,
            min_clicks=max(2, int(min_clicks)),
            ridge_alpha=max(1e-6, float(ridge_alpha)),
            enable_click_adaptation=bool(adapt_clicks),
            publish_shm=True,
        )
        try:
            pub.start()
        except Exception as exc:
            with self._lock:
                self._last_error = str(exc)
            raise RuntimeError(f"Could not start monocular gaze publisher: {exc}") from exc

        with self._lock:
            self._publisher = pub
            self._last_error = ""
        return self.gaze_status()

    def stop_gaze(self) -> dict[str, Any]:
        with self._lock:
            pub = self._publisher
            self._publisher = None
        if pub is not None:
            try:
                pub.stop()
            except Exception:
                logger.debug("Error stopping monocular publisher", exc_info=True)
        return self.gaze_status()

    def set_display_mode(self, mode: str, connector: str | None = None) -> dict[str, Any]:
        """Persist the screen target and restart the live publisher to apply it."""
        from keyless.gaze.monocular import DISPLAY_MODES

        mode = (mode or "all").strip().lower()
        if mode not in DISPLAY_MODES:
            raise ValueError(f"display_mode must be one of {', '.join(DISPLAY_MODES)}")
        connector = (connector or "").strip()
        cfg = AppConfig.load(self.paths.settings_path)
        if cfg.display_mode != mode or cfg.display_connector != connector:
            cfg.display_mode = mode
            cfg.display_connector = connector
            cfg.save(self.paths.settings_path)
        with self._lock:
            pub = self._publisher
        if pub is not None and (
            getattr(pub, "display_mode", "all") != mode
            or getattr(pub, "display_connector", "") != connector
        ):
            camera_mode = getattr(pub, "requested_mode", "auto")
            min_clicks = int(getattr(pub, "min_clicks", 5))
            ridge_alpha = float(getattr(pub, "ridge_alpha", 0.01))
            self.stop_gaze()
            return self.start_gaze(
                camera_mode=camera_mode,
                min_clicks=min_clicks,
                ridge_alpha=ridge_alpha,
            )
        return self.gaze_status()

    def reset_adaptation(self) -> dict[str, Any]:
        with self._lock:
            pub = self._publisher
        if pub is not None:
            pub.estimator.reset()
        return self.gaze_status()

    def undo_last_click(self) -> dict[str, Any]:
        with self._lock:
            pub = self._publisher
        if pub is not None:
            pub.estimator.undo_last()
        return self.gaze_status()

    def set_overlay_enabled(self, enabled: bool) -> dict[str, Any]:
        cfg = AppConfig.load(self.paths.settings_path)
        cfg.gaze_cursor_overlay = bool(enabled)
        cfg.save(self.paths.settings_path)
        with self._lock:
            pub = self._publisher
        if pub is not None:
            pub.enable_overlay = bool(enabled)
            if enabled and not pub.overlay_active:
                pub.start_overlay()
            elif not enabled:
                pub.stop_overlay()
        return self.gaze_status()

    def set_dev_monitor_border(self, enabled: bool) -> dict[str, Any]:
        cfg = AppConfig.load(self.paths.settings_path)
        cfg.dev_active_monitor_border = bool(enabled)
        cfg.save(self.paths.settings_path)
        with self._lock:
            pub = self._publisher
        if pub is not None:
            pub.set_dev_monitor_border(bool(enabled))
        return self.gaze_status()
