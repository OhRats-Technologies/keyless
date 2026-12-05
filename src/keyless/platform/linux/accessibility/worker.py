"""Subprocess AT-SPI worker used when the app venv lacks ``gi``.

The client speaks one JSON line per call. The worker runs under the system
python (``/usr/bin/python3``) so it can import PyGObject even when Keyless runs
in an isolated virtualenv.
"""

from __future__ import annotations

import json
import logging
import os
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def _bootstrap_import_path() -> None:
    """Make ``keyless`` importable when this file runs as a plain script."""
    if __name__ != "__main__":
        return
    # src/ (or site-packages/) is four levels above this file.
    source_root = Path(__file__).resolve().parents[4]
    if str(source_root) not in sys.path:
        sys.path.insert(0, str(source_root))


_bootstrap_import_path()

from keyless.platform.linux.accessibility.engine import AtspiDirectEngine  # noqa: E402


class AtspiSubprocessWorker:
    """Thread-safe JSON-line client for ``python worker.py --worker``."""

    def __init__(self, python_bin: str = "/usr/bin/python3") -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        if not os.path.exists(python_bin):
            return
        try:
            self._proc = subprocess.Popen(
                [python_bin, os.path.abspath(__file__), "--worker"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
            )
            resp = self.call("ping")
            if not resp or not resp.get("ok"):
                self.close()
        except Exception as exc:
            logger.debug("AT-SPI worker startup failed: %s", exc)
            self.close()

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def call(self, method: str, **params: Any) -> dict[str, Any] | None:
        with self._lock:
            if not self.alive or self._proc is None:
                return None
            if self._proc.stdin is None or self._proc.stdout is None:
                return None
            try:
                self._proc.stdin.write(json.dumps({"method": method, "params": params}) + "\n")
                self._proc.stdin.flush()
                line = self._proc.stdout.readline()
                return json.loads(line) if line else None
            except Exception as exc:
                logger.debug("AT-SPI worker call '%s' failed: %s", method, exc)
                return None

    def close(self) -> None:
        with self._lock:
            proc, self._proc = self._proc, None
            if proc is None:
                return
            try:
                if proc.stdin:
                    proc.stdin.close()
                proc.terminate()
                proc.wait(timeout=1.0)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass


def _error_response(exc: Exception) -> dict[str, Any]:
    return {"ok": False, "error": str(exc)}


def dispatch(engine: AtspiDirectEngine, method: str, params: dict[str, Any]) -> dict[str, Any]:
    handlers = {
        "ping": lambda: {"ok": True},
        "get_active_window_info": lambda: {"ok": True, "data": engine.get_active_window_info()},
        "focus_window": lambda: {"ok": True, "data": {"focused": engine.focus_window(**params)}},
        "scan_active_window": lambda: {"ok": True, "data": engine.scan_active_window(**params)},
        "invoke": lambda: {"ok": True, "data": engine.invoke(**params)},
    }
    handler = handlers.get(method)
    if handler is None:
        return {"ok": False, "error": f"Unknown method: {method}"}
    try:
        return handler()
    except Exception as exc:  # the transport must answer every request
        return _error_response(exc)


def run_worker() -> None:  # pragma: no cover - runs under /usr/bin/python3
    engine = AtspiDirectEngine()
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
            response = dispatch(engine, str(request.get("method")), request.get("params") or {})
        except Exception as exc:
            response = _error_response(exc)
        sys.stdout.write(json.dumps(response) + "\n")
        sys.stdout.flush()


if __name__ == "__main__":  # pragma: no cover
    if "--worker" in sys.argv:
        run_worker()
