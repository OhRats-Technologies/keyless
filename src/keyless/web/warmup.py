"""Pursuit warm-up profile: start/status/cancel plus the saved-profile file."""

from __future__ import annotations

from typing import Any


class WarmupMixin:
    def calibration_profile(self) -> dict[str, Any]:
        from keyless.gaze.profile import GazeProfile, profile_path

        prof = GazeProfile.load(profile_path(self.paths.config_dir))
        return {"has_profile": prof is not None, "profile": prof.public() if prof else None}

    def start_calibration(self, *, connector: str | None = None, use_overlay: bool = True) -> dict[str, Any]:
        from keyless.gaze.calibration import CalibrationSession

        with self._lock:
            sess = self._calibration
        if sess is not None and not sess.finished:
            return sess.status()
        with self._lock:
            pub = self._publisher
        if pub is None:
            self.start_gaze()
            with self._lock:
                pub = self._publisher
        if pub is None:
            raise RuntimeError(self._last_error or "Camera is not available.")
        sess = CalibrationSession(pub, connector=connector, use_overlay=use_overlay)
        with self._lock:
            self._calibration = sess
        sess.start()
        return sess.status()

    def calibration_status(self) -> dict[str, Any]:
        with self._lock:
            sess = self._calibration
        if sess is None:
            return {"state": "idle", **self.calibration_profile()}
        out = sess.status()
        if sess.finished:
            out.update(self.calibration_profile())
        return out

    def set_calibration_viewport(self, fullscreen: bool) -> dict[str, Any]:
        with self._lock:
            sess = self._calibration
        if sess is not None:
            sess.set_viewport(fullscreen)
        return self.calibration_status()

    def cancel_calibration(self) -> dict[str, Any]:
        with self._lock:
            sess = self._calibration
        if sess is not None:
            sess.cancel()
        return self.calibration_status()

    def forget_calibration(self) -> dict[str, Any]:
        """Delete the warm-up profile; tracking falls back to the cold-start prior."""
        from keyless.gaze.profile import profile_path

        try:
            profile_path(self.paths.config_dir).unlink(missing_ok=True)
        except OSError:
            pass
        with self._lock:
            pub = self._publisher
        if pub is not None:
            pub.estimator.profile = None
            pub.estimator.learner = pub.estimator._cold_start_learner()
            pub.estimator.reset()
        return self.calibration_profile()
