"""Contract and selection tests for the first-class OhRats Water local GPU provider."""

from __future__ import annotations

import json

import httpx

from keyless.config.schema import AppConfig
from keyless.models.providers.base import LatencyClass, ProviderState
from keyless.models.providers.catalog import provider_options, provider_summary
from keyless.models.providers.selection import (
    WaterSelection,
    build_provider,
    gaze_vlm_selection,
    text_selection,
)
from keyless.models.providers.water import WaterProvider, detect_gpu_acceleration


def _fake_water_transport(*, vision: bool = True, model_id: str = "OhRats/Qwen3.5-9B-Water") -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/health":
            return httpx.Response(
                200,
                json={
                    "status": "ok",
                    "server": "water",
                    "loaded_model": model_id,
                    "model_type": "qwen3_5",
                    "decode_backend": "qwen35_fused_flash_decode_graph",
                    "vision": vision,
                    "vram_gb": 11.2,
                },
            )
        if request.url.path == "/v1/models":
            return httpx.Response(
                200,
                json={
                    "object": "list",
                    "data": [
                        {
                            "id": model_id,
                            "object": "model",
                            "owned_by": "water",
                            "loaded": True,
                            "capabilities": {"vision": vision, "video": False},
                        }
                    ],
                },
            )
        if request.url.path == "/v1/chat/completions":
            body = json.loads(request.content.decode("utf-8"))
            user_msg = body["messages"][-1]["content"]
            has_img = isinstance(user_msg, list) and any(
                p.get("type") == "image_url" for p in user_msg
            )
            reply = json.dumps({"action": "click", "target": "Deploy", "saw_image": has_img})
            return httpx.Response(
                200,
                json={"choices": [{"message": {"content": reply}}]},
            )
        if request.url.path == "/api/v1/load":
            body = json.loads(request.content.decode("utf-8"))
            return httpx.Response(200, json={"status": "loaded", "model": body.get("model")})
        return httpx.Response(404, json={"error": "not found"})

    return httpx.MockTransport(handler)


def test_water_provider_status_and_multimodal_complete() -> None:
    provider = WaterProvider(
        "OhRats/Qwen3.5-9B-Water",
        base_url="http://127.0.0.1:8000",
        transport=_fake_water_transport(vision=True),
    )
    status = provider.status()
    assert status.state is ProviderState.READY
    assert status.extra["vision"] is True
    assert provider.capabilities.local is True
    assert provider.capabilities.image_input is True
    assert provider.capabilities.latency_class is LatencyClass.FAST

    reply = provider.complete(
        "Return JSON.",
        "Click Deploy",
        json=True,
        images=(b"\x89PNG\r\n\x1a\nfake",),
    )
    parsed = json.loads(reply)
    assert parsed["action"] == "click"
    assert parsed["saw_image"] is True


def test_water_selection_explicit_and_auto(monkeypatch) -> None:
    cfg = AppConfig(llm_provider="water", gaze_vlm_provider="water")
    sel = text_selection(cfg)
    assert isinstance(sel, WaterSelection)
    assert isinstance(build_provider(sel), WaterProvider)
    assert isinstance(gaze_vlm_selection(cfg), WaterSelection)

    monkeypatch.setattr(
        "keyless.models.providers.selection.probe_water_health",
        lambda _url: {"status": "ok", "loaded_model": "OhRats/Qwen3.5-9B-Water", "vision": True},
    )
    auto_cfg = AppConfig(llm_provider="auto", llm_backend="auto", gaze_vlm_provider="auto")
    assert isinstance(text_selection(auto_cfg), WaterSelection)
    assert isinstance(gaze_vlm_selection(auto_cfg), WaterSelection)


def test_water_appears_first_in_provider_summary(monkeypatch) -> None:
    monkeypatch.setattr(
        "keyless.models.providers.catalog.probe_water_health",
        lambda _url: {"status": "ok", "loaded_model": "OhRats/Qwen3.5-9B-Water", "vision": True},
    )
    cfg = AppConfig(llm_provider="water", llm_backend="water")
    summary = provider_summary(cfg)
    assert summary["providers"][0]["id"] == "water"
    assert summary["providers"][0]["ready"] is True
    assert summary["active_id"] == "water"
    assert summary["recommended_id"] == "water"


def test_gpu_detection_reports_structured_dict() -> None:
    info = detect_gpu_acceleration()
    assert set(info.keys()) >= {"supported", "backend", "device", "detail"}
    assert isinstance(info["supported"], bool)
