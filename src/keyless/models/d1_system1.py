"""Client for the persistent LiquidAI d1-2B System-1 MLX worker.

Provides zero-output-token voice command gating / intent classification (~88ms)
and calibrated native-crop UI bounding-box grounding (~230ms) without blocking
daemon startup or requiring MLX inside the main Python venv.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import subprocess
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_D1_MODEL = "LiquidAI/d1-2B-MLX-8bit"
DEFAULT_CHATTER_THRESHOLD = 0.85


@dataclass(frozen=True)
class SystemOneRouteDecision:
    is_command: float
    intent: str
    intent_confidence: float
    target: str = ""
    target_found: float = 0.0
    latency_ms: float = 0.0


@dataclass(frozen=True)
class SystemOneBoxResult:
    box: dict[str, float] | None
    found: float
    confidence: float
    latency_ms: float = 0.0


def find_d1_python() -> Path | None:
    """Locate a Python interpreter that can run ``d1_worker.py`` with ``mlx_vlm``."""
    env_py = os.environ.get("KEYLESS_D1_PYTHON", "").strip()
    if env_py:
        p = Path(env_py)
        return p if p.is_file() else None

    candidates = [
        Path.home() / "Library" / "Application Support" / "Keyless" / "runtimes" / "mlx" / "bin" / "python",
        Path(__file__).resolve().parents[5] / ".venv-mlx" / "bin" / "python",
        Path(__file__).resolve().parents[4] / ".venv-mlx" / "bin" / "python",
    ]
    for cand in candidates:
        if cand.is_file():
            return cand
    return None


class D1SystemOneClient:
    """Persistent JSON-over-stdio client for ``d1_worker.py``."""

    def __init__(
        self,
        *,
        python_bin: Path | None = None,
        model_id: str = DEFAULT_D1_MODEL,
        chatter_threshold: float = DEFAULT_CHATTER_THRESHOLD,
    ) -> None:
        self.python_bin = python_bin if python_bin is not None else find_d1_python()
        self.model_id = model_id
        self.chatter_threshold = float(chatter_threshold)
        self._proc: subprocess.Popen[str] | None = None
        self._ready = False
        self._closed = False
        self._lock = threading.Lock()
        self._start_thread: threading.Thread | None = None

    @property
    def available(self) -> bool:
        return (
            not self._closed
            and self._ready
            and self._proc is not None
            and self._proc.poll() is None
        )

    def warm_async(self) -> None:
        """Start and load d1-2B in a background thread so daemon boot never stalls."""
        if self._closed or self.python_bin is None:
            return
        with self._lock:
            if self._start_thread is not None and self._start_thread.is_alive():
                return
            if self.available:
                return
            t = threading.Thread(target=self._start_worker, name="keyless-d1-warm", daemon=True)
            self._start_thread = t
            t.start()

    def _start_worker(self) -> None:
        if self.python_bin is None or self._closed:
            return
        worker_script = Path(__file__).resolve().with_name("d1_worker.py")
        env = dict(os.environ)
        env["KEYLESS_D1_MODEL"] = self.model_id
        try:
            proc = subprocess.Popen(
                [str(self.python_bin), str(worker_script)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                bufsize=1,
                env=env,
            )
        except OSError as exc:
            logger.info("d1 System-1 worker could not start: %s", exc)
            return

        ready_line = proc.stdout.readline() if proc.stdout is not None else ""
        try:
            banner = json.loads(ready_line) if ready_line else {}
        except ValueError:
            banner = {}

        if not banner.get("ready"):
            logger.info("d1 System-1 worker failed to initialize: %s", banner.get("error", "no banner"))
            try:
                proc.terminate()
            except OSError:
                pass
            return

        with self._lock:
            if self._closed:
                try:
                    proc.terminate()
                except OSError:
                    pass
                return
            self._proc = proc
            self._ready = True
        logger.info(
            "d1 System-1 ready (%s, %.0fms load)",
            banner.get("model", self.model_id),
            float(banner.get("load_ms", 0.0)),
        )

    def _request(self, payload: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            if not self.available or self._proc is None:
                return None
            proc = self._proc
            if proc.stdin is None or proc.stdout is None:
                return None
            try:
                proc.stdin.write(json.dumps(payload, separators=(",", ":")) + "\n")
                proc.stdin.flush()
                line = proc.stdout.readline()
            except OSError:
                self._ready = False
                return None
            if not line:
                self._ready = False
                return None
            try:
                resp = json.loads(line)
            except ValueError:
                return None
            if not isinstance(resp, dict) or not resp.get("ok"):
                return None
            return resp

    def route_voice(
        self, transcript: str, *, active_app: str = ""
    ) -> SystemOneRouteDecision | None:
        """Single-pass zero-token chatter gate + intent + target slot."""
        resp = self._request(
            {
                "op": "route",
                "transcript": transcript,
                "active_app": active_app,
            }
        )
        if resp is None:
            return None
        return SystemOneRouteDecision(
            is_command=float(resp.get("is_command", 0.0)),
            intent=str(resp.get("intent", "ignore")),
            intent_confidence=float(resp.get("intent_confidence", 0.0)),
            target=str(resp.get("target", "") or ""),
            target_found=float(resp.get("target_found", 0.0)),
            latency_ms=float(resp.get("latency_ms", 0.0)),
        )

    def locate_box(
        self,
        query: str,
        image_bytes: bytes,
        *,
        context: str = "Desktop screenshot",
    ) -> SystemOneBoxResult | None:
        """Single-pass calibrated UI bounding-box localization."""
        b64 = base64.b64encode(image_bytes).decode("ascii")
        resp = self._request(
            {
                "op": "box",
                "query": query,
                "context": context,
                "image_b64": b64,
            }
        )
        if resp is None:
            return None
        raw_box = resp.get("box")
        box = dict(raw_box) if isinstance(raw_box, dict) else None
        return SystemOneBoxResult(
            box=box,
            found=float(resp.get("found", 0.0)),
            confidence=float(resp.get("confidence", 0.0)),
            latency_ms=float(resp.get("latency_ms", 0.0)),
        )

    def select_ax(
        self,
        query: str,
        candidates: list[tuple[str, str]],
        *,
        active_app: str = "",
        min_confidence: float = 0.85,
    ) -> tuple[str, float] | None:
        """Disambiguate a paraphrased click target over AX labels in one forward pass."""
        if not query or not candidates:
            return None
        resp = self._request(
            {
                "op": "select_ax",
                "query": query,
                "active_app": active_app,
                "candidates": [
                    {"id": cid, "label": label} for cid, label in candidates[:16]
                ],
            }
        )
        if resp is None:
            return None
        choice = str(resp.get("choice", "none"))
        conf = float(resp.get("confidence", 0.0))
        if choice == "none" or conf < min_confidence:
            return None
        return choice, conf

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._ready = False
            proc = self._proc
            self._proc = None
        if proc is not None:
            try:
                if proc.stdin is not None:
                    proc.stdin.close()
            except OSError:
                pass
            try:
                proc.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                try:
                    proc.terminate()
                    proc.wait(timeout=1.0)
                except Exception:
                    try:
                        proc.kill()
                    except OSError:
                        pass


__all__ = [
    "DEFAULT_CHATTER_THRESHOLD",
    "DEFAULT_D1_MODEL",
    "D1SystemOneClient",
    "SystemOneBoxResult",
    "SystemOneRouteDecision",
    "find_d1_python",
]
