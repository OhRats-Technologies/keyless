"""First-class local GPU provider for OhRats Water (https://github.com/OhRats-Technologies/water).

Water serves quantized LLMs and multimodal VLMs (such as OhRats/Qwen3.5-9B-Water 4.0b)
behind an OpenAI-compatible HTTP endpoint with CUDA Graphs, Trellis2D Tensor Core kernels,
and a /health capability probe.
"""

from __future__ import annotations

import base64
import logging
import platform
import shutil
import subprocess
import sys
from typing import Any, Sequence

import httpx

from keyless.models.providers.base import (
    BaseProvider,
    LatencyClass,
    ProviderCapabilities,
    ProviderError,
    ProviderState,
    ProviderStatus,
)
from keyless.models.reasoning import TAP, split_think

logger = logging.getLogger(__name__)

DEFAULT_WATER_URL = "http://127.0.0.1:8000"
DEFAULT_WATER_MODEL = "OhRats/Qwen3.5-9B-Water"
_TIMEOUT = httpx.Timeout(5.0, read=60.0)


def detect_gpu_acceleration() -> dict[str, Any]:
    """Detect supported GPU acceleration (Apple Silicon Metal or NVIDIA CUDA).

    Keyless does not support CPU-only systems.
    """
    if sys.platform == "darwin":
        arch = platform.machine().lower()
        if arch in ("arm64", "aarch64"):
            return {
                "supported": True,
                "backend": "metal",
                "device": f"Apple Silicon ({arch})",
                "detail": "Apple Silicon MLX/Metal GPU detected.",
            }
        return {
            "supported": False,
            "backend": "none",
            "device": arch or "unknown",
            "detail": "Intel Macs without Apple Silicon MLX are not supported.",
        }

    nvidia_smi = shutil.which("nvidia-smi")
    if nvidia_smi:
        try:
            proc = subprocess.run(
                [nvidia_smi, "--query-gpu=name,memory.total", "--format=csv,noheader"],
                capture_output=True,
                text=True,
                timeout=3.0,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                first = proc.stdout.strip().splitlines()[0].strip()
                return {
                    "supported": True,
                    "backend": "cuda",
                    "device": first,
                    "detail": f"NVIDIA CUDA GPU detected ({first}); ready for Water.",
                }
        except (OSError, subprocess.SubprocessError):
            pass

    return {
        "supported": False,
        "backend": "none",
        "device": "CPU-only",
        "detail": (
            "CPU-only systems are not supported. Keyless requires an NVIDIA CUDA GPU "
            "(Water) or Apple Silicon Mac (MLX)."
        ),
    }


def _normalize_water_base(base_url: str) -> str:
    url = (base_url or DEFAULT_WATER_URL).strip().rstrip("/")
    if url.endswith("/v1"):
        url = url[:-3].rstrip("/")
    return url or DEFAULT_WATER_URL


def probe_water_health(
    base_url: str = DEFAULT_WATER_URL,
    *,
    timeout: float = 0.25,
    transport: httpx.BaseTransport | None = None,
) -> dict[str, Any] | None:
    """Probe Water's ``/health`` endpoint; return parsed JSON dict if reachable, else None."""
    root = _normalize_water_base(base_url)
    try:
        with httpx.Client(timeout=timeout, transport=transport) as client:
            resp = client.get(f"{root}/health")
        if resp.status_code != 200:
            return None
        payload = resp.json()
        if not isinstance(payload, dict):
            return None
        if payload.get("status") != "ok":
            return None
        return payload
    except Exception:
        return None


def _image_part(data: bytes) -> dict[str, object]:
    mime = "image/jpeg" if data.startswith(b"\xff\xd8") else "image/png"
    encoded = base64.b64encode(data).decode("ascii")
    return {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{encoded}"}}


class WaterProvider(BaseProvider):
    """First-class local GPU client for OhRats Water (``serve_water.py`` / ``water_server``)."""

    id = "water"
    display_name = "Water (Local GPU)"

    def __init__(
        self,
        model: str = "",
        *,
        base_url: str = DEFAULT_WATER_URL,
        timeout: httpx.Timeout | None = None,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        self.base_url = _normalize_water_base(base_url)
        self.model = (model or DEFAULT_WATER_MODEL).strip()
        self._timeout = timeout or _TIMEOUT
        self._transport = transport
        self.capabilities = ProviderCapabilities(
            text=True,
            json_mode=True,
            image_input=True,
            streaming=True,
            latency_class=LatencyClass.FAST,
            local=True,
        )

    def _client(self) -> httpx.Client:
        return httpx.Client(
            timeout=self._timeout,
            headers={"Content-Type": "application/json"},
            transport=self._transport,
        )

    def list_models(self) -> list[dict[str, Any]]:
        """Query ``GET /v1/models`` on the Water server."""
        with self._client() as client:
            resp = client.get(f"{self.base_url}/v1/models")
        if resp.status_code != 200:
            raise ProviderError(f"Water /v1/models returned HTTP {resp.status_code}.")
        data = resp.json().get("data") or []
        return [item for item in data if isinstance(item, dict) and item.get("id")]

    def load_model(self, model_id: str | None = None) -> dict[str, Any]:
        """Request Water's JIT daemon to load ``model_id`` via ``POST /api/v1/load``."""
        target = (model_id or self.model).strip()
        with self._client() as client:
            resp = client.post(f"{self.base_url}/api/v1/load", json={"model": target})
        if resp.status_code >= 400:
            raise ProviderError(f"Water /api/v1/load returned HTTP {resp.status_code}.")
        return dict(resp.json())

    def unload_model(self) -> dict[str, Any]:
        """Request Water's JIT daemon to unload the active model."""
        with self._client() as client:
            resp = client.post(f"{self.base_url}/api/v1/unload", json={})
        if resp.status_code >= 400:
            raise ProviderError(f"Water /api/v1/unload returned HTTP {resp.status_code}.")
        return dict(resp.json())

    def status(self) -> ProviderStatus:
        health = probe_water_health(
            self.base_url,
            timeout=2.0,
            transport=self._transport,
        )
        if health is None:
            return ProviderStatus(
                ProviderState.UNREACHABLE,
                f"Water server not reachable at {self.base_url}. Start it with `python3 scripts/serve_water.py`.",
                model=self.model,
            )

        vision = bool(health.get("vision", False))
        loaded_model = str(health.get("loaded_model") or "")
        model_type = str(health.get("model_type") or "")
        decode_backend = str(health.get("decode_backend") or "")
        self.capabilities = ProviderCapabilities(
            text=True,
            json_mode=True,
            image_input=vision,
            streaming=True,
            latency_class=LatencyClass.FAST,
            local=True,
        )

        models: list[str] = []
        try:
            models = [str(item["id"]) for item in self.list_models()]
        except Exception:
            if loaded_model:
                models = [loaded_model]

        active_model = loaded_model or self.model
        return ProviderStatus(
            ProviderState.READY,
            f"Water ready ({active_model or 'loaded'}, vision={'on' if vision else 'off'}).",
            model=active_model,
            extra={
                "models": models,
                "vision": vision,
                "model_type": model_type,
                "decode_backend": decode_backend,
                "vram_gb": health.get("vram_gb"),
                "base_url": self.base_url,
            },
        )

    def complete(
        self,
        system: str,
        user: str,
        *,
        json: bool = False,
        images: Sequence[bytes] = (),
    ) -> str:
        messages: list[dict[str, object]] = []
        if system:
            messages.append({"role": "system", "content": system})
        if images:
            content: list[dict[str, object]] = [{"type": "text", "text": user}]
            content.extend(_image_part(img) for img in images)
            messages.append({"role": "user", "content": content})
        else:
            messages.append({"role": "user", "content": user})

        payload: dict[str, object] = {
            "model": self.model or DEFAULT_WATER_MODEL,
            "messages": messages,
            "temperature": 0.0,
            "max_tokens": 512 if json else 1024,
            "stream": False,
        }
        if json:
            payload["response_format"] = {"type": "json_object"}
            payload["reasoning_effort"] = "none"
            payload["chat_template_kwargs"] = {"enable_thinking": False}

        thought = TAP.open(self.model or DEFAULT_WATER_MODEL)
        try:
            with self._client() as client:
                response = client.post(f"{self.base_url}/v1/chat/completions", json=payload)
        except httpx.HTTPError as exc:
            thought.close()
            raise ProviderError(
                f"Water request failed at {self.base_url}: {type(exc).__name__}."
            ) from exc

        if response.status_code >= 400:
            thought.close()
            raise ProviderError(f"Water returned HTTP {response.status_code}: {response.text[:240]}")

        try:
            body = response.json()
            msg = body["choices"][0]["message"]
            raw_content = str(msg.get("content") or "")
            reasoning = str(msg.get("reasoning_content") or "")
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            thought.close()
            raise ProviderError("Water returned an unexpected response payload.") from exc

        inline_think, answer = split_think(raw_content)
        combined_think = "\n\n".join(p for p in (reasoning.strip(), inline_think) if p)
        if combined_think:
            thought.update(combined_think)
        thought.close()
        return answer
