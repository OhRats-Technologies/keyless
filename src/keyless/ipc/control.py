"""Loopback control plane serving the web UI.

``keyless serve`` exposes a localhost-only HTTP API. No auth beyond loopback
bind: bind 127.0.0.1 only and never 0.0.0.0.

The route inventory is data in :mod:`keyless.ipc.routes`; handlers are grouped
by resource under :mod:`keyless.ipc.handlers`. This module owns wiring, the
HTTP adapter and the server lifecycle only.

Upward dependencies (``keyless.web`` and ``keyless.diagnostics``) are injected
by the daemon: a gaze manager, a model job service, a doctor collector and the
static asset directory. A server constructed without them serves status,
config, history and setup, and returns 503 for routes that need the missing
service.
"""

from __future__ import annotations

import logging
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Callable
from urllib.parse import parse_qs, urlparse

from keyless.config.paths import AppPaths, current_paths
from keyless.ipc.http import (
    Request,
    RequestRejected,
    Response,
    query_first,
    send_json,
    send_response,
)
from keyless.ipc.model_jobs import ModelService, NullModelService
from keyless.ipc.routes import find_route

logger = logging.getLogger(__name__)


class ControlServer:
    """Owns one DaemonController + HistoryStore behind a loopback HTTP server."""

    _EVENT_POLL_S = 1.0
    _MAX_EVENT_STREAMS = 24

    def __init__(
        self,
        paths: AppPaths | None = None,
        *,
        gaze_manager: Any = None,
        model_service: ModelService | None = None,
        doctor: Callable[[], dict[str, object]] | None = None,
        static_dir: Path | None = None,
        manual_input_command: Callable[[], str] | None = None,
    ) -> None:
        from keyless.core.history import HistoryStore
        from keyless.core.lifecycle import DaemonController

        self.paths = paths or current_paths()
        self.controller = DaemonController(paths=self.paths)
        self.history = HistoryStore(self.paths)
        # Injected by the daemon; see the module docstring.
        self.gaze_manager = gaze_manager
        self.model_service: ModelService = model_service or NullModelService()
        self.doctor = doctor
        self.static_dir = static_dir
        self.manual_input_command = manual_input_command or (lambda: "")
        # Injected by the host; the UI contract builder has no default.
        self.ui_contract_builder: Callable[..., dict[str, object]] | None = None
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        # Live change stream (GET /v1/events): bounded subscriber set; each
        # stream polls its own snapshot on its request thread.
        self._event_streams: set[BaseHTTPRequestHandler] = set()
        self._event_lock = threading.Lock()
        self._events_stop = threading.Event()

    @property
    def port(self) -> int:
        assert self._httpd is not None
        return int(self._httpd.server_address[1])

    def _make_handler(self) -> type[BaseHTTPRequestHandler]:
        server = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:  # noqa: D102 - quiet
                return

            def _route(self) -> None:
                parsed = urlparse(self.path)
                path = parsed.path.rstrip("/") or "/"
                found = find_route(self.command, path)
                if found is None:
                    send_json(self, {"error": f"unknown route {path}"}, status=404)
                    return
                route, params = found
                request = Request(
                    server=server,
                    method=self.command,
                    path=path,
                    query=query_first(parse_qs(parsed.query)),
                    params=params,
                    raw=self,
                )
                try:
                    result = route.handler(request)
                except RequestRejected as exc:
                    send_json(self, exc.payload, status=exc.status)
                    return
                except Exception:
                    # Expected conditions are typed states returned above; an
                    # exception that escapes a handler is a programming error.
                    logger.exception("unhandled error in %s %s", self.command, path)
                    send_json(self, {"error": "internal error"}, status=500)
                    return
                if isinstance(result, Response):
                    send_response(self, result)
                elif result is not None:
                    send_json(self, result)

            def do_GET(self) -> None:
                self._route()

            def do_POST(self) -> None:
                self._route()

            def do_PATCH(self) -> None:
                self._route()

            def do_DELETE(self) -> None:
                self._route()

        return Handler

    def start(self, host: str = "127.0.0.1", port: int = 0) -> int:
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise ValueError("Control plane binds loopback only.")
        self._httpd = ThreadingHTTPServer((host, port), self._make_handler())
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(
            target=self._httpd.serve_forever, name="keyless-control", daemon=True
        )
        self._thread.start()
        return self.port

    def stop(self) -> None:
        self._events_stop.set()
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        if self.gaze_manager is not None:
            try:
                self.gaze_manager.shutdown()
            except Exception:
                pass
            self.gaze_manager = None
        try:
            self.controller.quit()
        except Exception:
            pass
