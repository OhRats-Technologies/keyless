"""Live session recording: recorder lifecycle and click observer wiring."""

from __future__ import annotations

from typing import Any


class RecordingMixin:
    def start_recording(
        self,
        *,
        save_screenshots: bool = True,
        redact_text: bool = False,
        use_ocr: bool = True,
    ) -> dict[str, Any]:
        from keyless.gaze.collect import SessionCollector
        from keyless.gaze.recorder import (
            LinuxClickObserver,
            SessionRecorder,
            build_live_generator,
            build_live_screen_provider,
        )
        from keyless.platform.router import current_host

        with self._lock:
            if self._recorder is not None:
                return self.gaze_status()
            pub = self._publisher

        collector = SessionCollector(self.paths, redact_text=bool(redact_text))
        recorder = SessionRecorder(
            collector,
            build_live_generator(use_ocr=bool(use_ocr)),
            screen_provider=build_live_screen_provider(
                capture_pixels=bool(save_screenshots or use_ocr)
            ),
            frame_provider=self._latest_frame,
            save_screenshots=bool(save_screenshots),
        )

        def _handle_click(x: float, y: float) -> None:
            with self._lock:
                active_pub = self._publisher
            gaze_px = active_pub.latest_pixel() if active_pub is not None else None
            recorder.record_click(x, y, gaze_pixel=gaze_px)
            if active_pub is not None:
                active_pub.on_click(x, y)

        observer = None
        if current_host() == "linux":
            observer = LinuxClickObserver(_handle_click)
            if not observer.start():
                reason = observer.unavailable_reason
                recorder.close()
                with self._lock:
                    self._last_error = reason
                raise PermissionError(reason)

        with self._lock:
            self._recorder = recorder
            self._click_observer = observer
            self._last_error = ""
        return self.gaze_status()

    def _latest_frame(self) -> dict[str, Any] | None:
        with self._lock:
            pub = self._publisher
        return pub.latest_frame_section() if pub is not None else None

    def stop_recording(self) -> dict[str, Any]:
        with self._lock:
            obs = self._click_observer
            rec = self._recorder
            self._click_observer = None
            self._recorder = None
        if obs is not None:
            try:
                obs.stop()
            except Exception:
                pass
        saved_id = None
        saved_stats = None
        if rec is not None:
            rec.close()
            saved_id = rec.session_id
            saved_stats = rec.stats()
        status = self.gaze_status()
        status["last_saved"] = {"session_id": saved_id, "stats": saved_stats}
        return status
