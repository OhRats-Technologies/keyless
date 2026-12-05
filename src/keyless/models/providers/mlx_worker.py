"""Standalone JSON-over-stdio worker for local MLX vision-language models.

Runs inside an environment with ``mlx-vlm >= 0.8.0`` installed (e.g. ``.venv-mlx``).
Serves both text-only and multimodal (screenshot + text) completions for System-2
tasks (``ask ...``, shell generation, fallback intent routing) without going through
LM Studio's crashing ``batched_vision`` backend. Exits immediately when stdin closes.
"""

from __future__ import annotations

import base64
import io
import json
import os
import re
import sys
import time
from typing import Any

# Avoid shadowing site-packages `mlx_vlm` with the sibling `mlx_vlm.py` provider module.
_SCRIPT_DIR = str(os.path.dirname(os.path.abspath(__file__)))
sys.path = [p for p in sys.path if os.path.abspath(p or ".") != _SCRIPT_DIR]


def _emit(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def _strip_think(text: str) -> tuple[str, str]:
    """Split optional ``<think>...</think>`` reasoning from the final answer."""
    m = re.search(r"<think>(.*?)</think>(.*)", text, flags=re.DOTALL)
    if m:
        return m.group(1).strip(), m.group(2).strip()
    if "</think>" in text:
        reason, _, answer = text.partition("</think>")
        return reason.strip(), answer.strip()
    return "", text.strip()


def _decode_images(b64_list: list[str]) -> list[Any]:
    from PIL import Image

    images = []
    for raw_b64 in b64_list:
        raw = base64.b64decode(raw_b64)
        images.append(Image.open(io.BytesIO(raw)).convert("RGB"))
    return images


def main() -> int:
    model_path = os.environ.get("KEYLESS_MLX_VLM_MODEL", "").strip()
    if not model_path:
        _emit({"ready": False, "error": "KEYLESS_MLX_VLM_MODEL is not set"})
        return 1

    try:
        from mlx_vlm import generate, load
        from mlx_vlm.prompt_utils import apply_chat_template
        from mlx_vlm.utils import load_config

        t0 = time.perf_counter()
        model, processor = load(model_path)
        config = load_config(model_path)
        load_ms = (time.perf_counter() - t0) * 1000.0
    except Exception as exc:
        _emit({"ready": False, "error": str(exc)})
        return 1

    _emit({"ready": True, "model": model_path, "load_ms": round(load_ms, 1)})

    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            req = json.loads(raw)
        except ValueError as exc:
            _emit({"ok": False, "error": f"invalid json: {exc}"})
            continue

        op = str(req.get("op", "complete"))
        if op == "ping":
            _emit({"ok": True, "pong": True})
            continue
        if op != "complete":
            _emit({"ok": False, "error": f"unknown op: {op!r}"})
            continue

        t0 = time.perf_counter()
        try:
            system = str(req.get("system", "")).strip()
            user = str(req.get("user", "")).strip()
            images_b64 = req.get("images_b64") or []
            images = _decode_images(images_b64) if images_b64 else []
            max_tokens = int(req.get("max_tokens", 256))
            temperature = float(req.get("temperature", 0.1))
            enable_thinking = bool(req.get("enable_thinking", False))

            messages: list[dict[str, str]] = []
            if system:
                messages.append({"role": "system", "content": system})
            messages.append({"role": "user", "content": user})

            try:
                formatted = apply_chat_template(
                    processor,
                    config,
                    messages,
                    num_images=len(images),
                    enable_thinking=enable_thinking,
                )
            except TypeError:
                formatted = apply_chat_template(
                    processor,
                    config,
                    messages,
                    num_images=len(images),
                )

            kwargs: dict[str, Any] = {
                "max_tokens": max_tokens,
                "temperature": temperature,
                "verbose": False,
            }
            if images:
                kwargs["image"] = images
            out = generate(model, processor, formatted, **kwargs)
            raw_text = str(getattr(out, "text", out))
            reasoning, content = _strip_think(raw_text)
            _emit(
                {
                    "ok": True,
                    "content": content,
                    "reasoning": reasoning,
                    "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                }
            )
        except Exception as exc:
            _emit({"ok": False, "error": str(exc)})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
