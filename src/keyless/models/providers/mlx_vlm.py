"""Native Apple Silicon MLX-VLM provider (System-2 text + screenshot Q&A).

Wraps ``mlx_worker.py`` over stdio so local MLX vision models (such as
``LiquidAI/LFM3-VL-2B-MLX-4bit``) run directly on Metal without LM Studio's
crashing ``batched_vision`` backend or adding MLX to the core Python venv.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import subprocess
import threading
from pathlib import Path
from typing import Sequence

from keyless.models.d1_system1 import find_d1_python
from keyless.models.reasoning import TAP
from keyless.models.providers.base import (
    BaseProvider,
    LatencyClass,
    ProviderCapabilities,
    ProviderError,
    ProviderState,
    ProviderStatus,
)

logger = logging.getLogger(__name__)


def resolve_local_mlx_model(model_hint: str) -> Path | None:
    """Resolve a local path or LM Studio model id (e.g. ``lfm3-vl-2b-mlx``) to a directory."""
    raw = (model_hint or "").strip()
    if raw:
        direct = Path(raw).expanduser()
        if direct.is_dir() and (direct / "config.json").is_file():
            return direct

    roots = [
        Path.home() / ".lmstudio" / "models",
        Path.home() / ".cache" / "lm-studio" / "models",
    ]
    norm_hint = raw.lower().replace("_", "-")
    for root in roots:
        if not root.is_dir():
            continue
        for cfg in root.glob("*/*/config.json"):
            model_dir = cfg.parent
            name = model_dir.name.lower().replace("_", "-")
            if "mlx" not in name:
                continue
            if not norm_hint or norm_hint in name or name.startswith(norm_hint):
                return model_dir
    return None


class MlxVlmProvider(BaseProvider):
    """Local MLX-VLM provider backed by a persistent stdio worker."""

    id = "mlx_vlm"
    display_name = "Local MLX-VLM"
    capabilities = ProviderCapabilities(
        text=True,
        json_mode=True,
        image_input=True,
        streaming=False,
        latency_class=LatencyClass.FAST,
        local=True,
    )

    def __init__(
        self,
        model_path: str | Path,
        *,
        python_bin: Path | None = None,
        enable_thinking: bool = False,
    ) -> None:
        self.model_path = Path(model_path).expanduser()
        self.model = self.model_path.name
        self.python_bin = python_bin if python_bin is not None else find_d1_python()
        self.enable_thinking = bool(enable_thinking)
        self._proc: subprocess.Popen[str] | None = None
        self._ready = False
        self._closed = False
        self._lock = threading.Lock()

    def status(self) -> ProviderStatus:
        if self.python_bin is None or not self.python_bin.is_file():
            return ProviderStatus(
                ProviderState.NOT_INSTALLED,
                detail="mlx-vlm runtime venv not found.",
                model=self.model,
            )
        if not self.model_path.is_dir():
            return ProviderStatus(
                ProviderState.MODEL_MISSING,
                detail=f"MLX model directory missing: {self.model_path}",
                model=self.model,
            )
        return ProviderStatus(
            ProviderState.READY,
            detail=f"Local MLX-VLM ready ({self.model})",
            model=self.model,
        )

    def _ensure_worker_locked(self) -> subprocess.Popen[str]:
        if self._closed:
            raise ProviderError("MLX-VLM provider is closed.")
        if self._ready and self._proc is not None and self._proc.poll() is None:
            return self._proc
        if self.python_bin is None or not self.python_bin.is_file():
            raise ProviderError("mlx-vlm runtime python not installed.")
        if not self.model_path.is_dir():
            raise ProviderError(f"MLX model directory not found: {self.model_path}")

        worker_script = Path(__file__).resolve().with_name("mlx_worker.py")
        env = dict(os.environ)
        env["KEYLESS_MLX_VLM_MODEL"] = str(self.model_path)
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
            raise ProviderError(f"Could not launch MLX-VLM worker: {exc}") from exc

        banner_line = proc.stdout.readline() if proc.stdout is not None else ""
        try:
            banner = json.loads(banner_line) if banner_line else {}
        except ValueError:
            banner = {}
        if not banner.get("ready"):
            try:
                proc.terminate()
            except OSError:
                pass
            raise ProviderError(
                f"MLX-VLM worker failed to load {self.model}: {banner.get('error', 'no banner')}"
            )
        self._proc = proc
        self._ready = True
        logger.info(
            "MLX-VLM worker ready (%s, %.0fms load)",
            self.model,
            float(banner.get("load_ms", 0.0)),
        )
        return proc

    def warm(self) -> None:
        with self._lock:
            self._ensure_worker_locked()

    def complete(
        self,
        system: str,
        user: str,
        *,
        json: bool = False,
        images: Sequence[bytes] = (),
    ) -> str:
        payload = {
            "op": "complete",
            "system": system,
            "user": user,
            "images_b64": [base64.b64encode(img).decode("ascii") for img in images],
            "max_tokens": 8192,
            "temperature": 0.0 if json else 0.1,
            "enable_thinking": self.enable_thinking,
        }
        with self._lock:
            proc = self._ensure_worker_locked()
            if proc.stdin is None or proc.stdout is None:
                raise ProviderError("MLX-VLM worker pipes closed.")
            try:
                proc.stdin.write(
                    __import__("json").dumps(payload, separators=(",", ":")) + "\n"
                )
                proc.stdin.flush()
                line = proc.stdout.readline()
            except OSError as exc:
                self._ready = False
                raise ProviderError(f"MLX-VLM worker I/O failed: {exc}") from exc

        if not line:
            self._ready = False
            raise ProviderError("MLX-VLM worker exited unexpectedly.")
        try:
            resp = __import__("json").loads(line)
        except ValueError as exc:
            raise ProviderError(f"Invalid MLX-VLM worker response: {exc}") from exc
        if not resp.get("ok"):
            raise ProviderError(str(resp.get("error", "MLX-VLM completion failed.")))
        stream = TAP.open(self.model)
        stream.update(str(resp.get("reasoning", "")))
        stream.close()
        return str(resp.get("content", "")).strip()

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


__all__ = ["MlxVlmProvider", "resolve_local_mlx_model"]
