"""Engine-owned model download jobs, driven through injected model APIs.

The control plane never imports ``keyless.models``: the daemon supplies the
asset view and the download callable, so this module owns only the job state.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Callable, Protocol


@dataclass(frozen=True)
class ModelAssetView:
    id: str
    name: str
    size: int
    state: str
    ready: bool
    selected: str


@dataclass(frozen=True)
class DownloadView:
    percent: float
    bytes_done: int
    bytes_total: int
    file_name: str
    file_index: int
    file_count: int


ProgressSink = Callable[[DownloadView], None]
DownloadCallable = Callable[[ProgressSink, threading.Event], None]
AssetViewCallable = Callable[[], ModelAssetView]


class ModelService(Protocol):
    """The control plane's whole model surface, injected by the daemon."""

    def snapshot(self) -> dict[str, object]: ...

    def start_download(self) -> dict[str, object]: ...

    def cancel_download(self) -> dict[str, object]: ...


@dataclass
class _Job:
    """One background model download, polled by every shell."""

    state: str = "downloading"
    percent: float = 0.0
    bytes_done: int = 0
    bytes_total: int = 0
    file_name: str = ""
    file_index: int = 0
    file_count: int = 0
    error: str = ""
    cancel: threading.Event = field(default_factory=threading.Event)

    def as_dict(self) -> dict[str, object]:
        return {
            "state": self.state,
            "percent": round(self.percent, 1),
            "bytes_done": self.bytes_done,
            "bytes_total": self.bytes_total,
            "file_name": self.file_name,
            "file_index": self.file_index,
            "file_count": self.file_count,
            "error": self.error,
        }


class ModelJobService:
    """Owns the pinned speech model's status and its single active download."""

    def __init__(self, asset: AssetViewCallable, download: DownloadCallable) -> None:
        self._asset = asset
        self._download = download
        self._lock = threading.Lock()
        self._job: _Job | None = None

    def snapshot(self) -> dict[str, object]:
        view = self._asset()
        with self._lock:
            job = self._job.as_dict() if self._job is not None else None
        return {
            "id": view.id,
            "name": view.name,
            "display_name": view.name,
            "size": view.size,
            "state": view.state,
            "ready": view.ready,
            "selected": view.selected,
            "job": job,
        }

    def start_download(self) -> dict[str, object]:
        """Start the verified download on a daemon thread, never the HTTP thread."""
        with self._lock:
            if self._job is not None and self._job.state in (
                "downloading",
                "verifying",
            ):
                return {"started": False, "busy": True}
            job = _Job()
            self._job = job

        def run() -> None:
            def on_progress(update: DownloadView) -> None:
                self._apply_progress(job, update)

            try:
                self._download(on_progress, job.cancel)
            except Exception as exc:
                self._finish(job, state="failed", error=str(exc))
                return
            if job.cancel.is_set():
                self._finish(job, state="cancelled", error="Stopped")
            else:
                self._finish(job, state="ready", percent=100.0)

        threading.Thread(target=run, name="keyless-model-download", daemon=True).start()
        return {"started": True, "busy": False}

    def _apply_progress(self, job: _Job, update: DownloadView) -> None:
        with self._lock:
            job.percent = update.percent
            job.bytes_done = update.bytes_done
            job.bytes_total = update.bytes_total
            job.file_name = update.file_name
            job.file_index = update.file_index
            job.file_count = update.file_count

    def _finish(
        self,
        job: _Job,
        *,
        state: str,
        percent: float | None = None,
        error: str = "",
    ) -> None:
        with self._lock:
            job.state = state
            job.error = error
            if percent is not None:
                job.percent = percent

    def cancel_download(self) -> dict[str, object]:
        with self._lock:
            if self._job is None or self._job.state not in (
                "downloading",
                "verifying",
            ):
                return {"cancelled": False}
            self._job.cancel.set()
            return {"cancelled": True}


class NullModelService:
    """Stand-in when no model service is injected (tests, bare servers)."""

    def snapshot(self) -> dict[str, object]:
        return {
            "id": "",
            "name": "",
            "display_name": "",
            "size": 0,
            "state": "absent",
            "ready": False,
            "selected": "",
            "job": None,
        }

    def start_download(self) -> dict[str, object]:
        return {"started": False, "busy": False}

    def cancel_download(self) -> dict[str, object]:
        return {"cancelled": False}
