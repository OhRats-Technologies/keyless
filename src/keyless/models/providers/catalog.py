"""Provider discovery for the settings surface: presets, agents, model probes.

This is the only module outside the adapters that knows how to ask a provider
what it offers. Route handlers get plain JSON; no preset ids, environment
variables, registry entries or ACP clients leak past this boundary.
"""

from __future__ import annotations

import os
import socket
from typing import Any
from urllib.parse import urlparse

import httpx

from keyless.config.presets import get_preset, load_presets
from keyless.config.schema import AppConfig
from keyless.models.providers.acp_client import AcpClient
from keyless.models.providers.acp_registry import (
    offline_agent_spec,
    resolve_agent_binary,
)
from keyless.models.providers.ollama import OllamaProvider
from keyless.models.providers.secrets import keyring_available, resolve_api_key
from keyless.models.providers.water import WaterProvider, probe_water_health

# Curated ACP entries shown in the provider picker, in display order.
_ACP_CHOICES: tuple[tuple[str, str, str, str], ...] = (
    ("opencode", "OpenCode", "Open-source terminal coding agent via ACP", "opencode"),
    ("claude-acp", "Claude Code", "Anthropic Claude via ACP adapter", "claude"),
    ("codex-acp", "Codex", "OpenAI Codex via ACP adapter", "codex"),
)

_FALLBACK_EFFORTS: tuple[dict[str, str], ...] = (
    {"value": "low", "name": "Low (Fast)"},
    {"value": "medium", "name": "Medium"},
    {"value": "high", "name": "High"},
)

_FALLBACK_MODELS: tuple[dict[str, str], ...] = (
    {"value": "gpt-4o-mini", "name": "GPT-4o mini"},
    {"value": "gpt-4.1-mini", "name": "GPT-4.1 mini"},
    {"value": "gpt-4.1", "name": "GPT-4.1"},
)

_GEMINI_MODELS: tuple[dict[str, str], ...] = (
    {"value": "gemini-2.5-flash", "name": "Gemini 2.5 Flash"},
    {"value": "gemini-2.5-flash-lite", "name": "Gemini 2.5 Flash-Lite"},
    {"value": "gemini-2.5-pro", "name": "Gemini 2.5 Pro"},
    {"value": "gemini-2.0-flash", "name": "Gemini 2.0 Flash"},
    {"value": "gemini-3-flash-preview", "name": "Gemini 3 Flash (Preview)"},
    {"value": "gemini-3.1-pro-preview", "name": "Gemini 3.1 Pro (Preview)"},
)


def _reachable(host: str, port: int, *, timeout: float = 0.12) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _active_id(config: AppConfig) -> str:
    provider = config.llm_provider if config.llm_provider != "auto" else config.llm_backend
    if provider == "water" or (provider == "openai_compat" and config.llm_preset == "water"):
        return "water"
    if provider == "acp":
        return f"acp:{config.acp_agent_id}"
    if provider == "openai_compat" and config.llm_preset == "lmstudio":
        return "lmstudio"
    return provider


def _acp_choices(config: AppConfig) -> list[dict[str, Any]]:
    has_npx = resolve_agent_binary("npx") is not None
    choices: list[dict[str, Any]] = []
    for agent_id, name, description, binary in _ACP_CHOICES:
        ready = resolve_agent_binary(binary) is not None or (
            binary != "opencode" and has_npx
        )
        choices.append(
            {
                "id": f"acp:{agent_id}",
                "name": name,
                "kind": "ACP Agent",
                "description": description,
                "ready": ready,
                "needs_api_key": False,
                "has_api_key": False,
                "patch": {
                    "llm_provider": "acp",
                    "llm_backend": "acp",
                    "acp_agent_id": agent_id,
                },
            }
        )
    return choices


def _compat_status(config: AppConfig) -> tuple[str, bool, bool]:
    preset = get_preset(config.llm_preset or "openai")
    if preset.local:
        parsed = urlparse(preset.base_url)
        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        return "Local LLM", _reachable(host, port), False
    has_key = bool(resolve_api_key(preset.id, preset.api_key_env))
    return "Cloud API", has_key, has_key


def provider_summary(config: AppConfig) -> dict[str, Any]:
    """The picker document: every known provider, its readiness, and the active one."""
    water_health = probe_water_health(config.water_url)
    water_up = water_health is not None
    water_loaded = str((water_health or {}).get("loaded_model") or config.water_model)
    water_vision = bool((water_health or {}).get("vision", False))
    ollama_up = _reachable("127.0.0.1", 11434) or resolve_agent_binary("ollama") is not None
    lmstudio_up = _reachable("127.0.0.1", 1234)
    gemini_has_key = bool(resolve_api_key("gemini", "GEMINI_API_KEY"))
    compat_kind, compat_ready, compat_has_key = _compat_status(config)
    compat_preset = get_preset(config.llm_preset or "openai")

    candidates = [
        {
            "id": "water",
            "name": "Water (Local GPU)",
            "kind": "Local GPU",
            "description": (
                f"First-class local GPU inference ({water_loaded}, vision={'on' if water_vision else 'off'})"
                if water_up
                else f"Start OhRats Water on {config.water_url} ({config.water_model})"
            ),
            "ready": water_up,
            "needs_api_key": False,
            "has_api_key": False,
            "patch": {
                "llm_provider": "water",
                "llm_backend": "water",
                "gaze_vlm_provider": "water",
            },
        },
        *_acp_choices(config),
        {
            "id": "ollama",
            "name": "Ollama (Local)",
            "kind": "Local LLM",
            "description": f"Offline local inference ({config.ollama_model})",
            "ready": ollama_up,
            "needs_api_key": False,
            "has_api_key": False,
            "patch": {"llm_provider": "ollama", "llm_backend": "ollama"},
        },
        {
            "id": "lmstudio",
            "name": "LM Studio (Local)",
            "kind": "Local LLM",
            "description": (
                f"Local server on :1234 ({config.llm_model})"
                if config.llm_preset == "lmstudio" and config.llm_model
                else "Local server on 127.0.0.1:1234"
            ),
            "ready": lmstudio_up,
            "needs_api_key": False,
            "has_api_key": False,
            "patch": {
                "llm_provider": "openai_compat",
                "llm_backend": "openai_compat",
                "llm_preset": "lmstudio",
            },
        },
        {
            "id": "gemini",
            "name": "Gemini API",
            "kind": "Cloud API",
            "description": f"Direct Google API ({config.gemini_model})",
            "ready": gemini_has_key,
            "needs_api_key": True,
            "has_api_key": gemini_has_key,
            "patch": {
                "llm_provider": "gemini",
                "llm_backend": "gemini",
                "llm_preset": "gemini",
            },
        },
        {
            "id": "openai_compat",
            "name": "OpenAI / Custom API",
            "kind": compat_kind,
            "description": f"OpenAI-compatible endpoint ({config.llm_preset})",
            "ready": compat_ready,
            "needs_api_key": not compat_preset.local,
            "has_api_key": compat_has_key,
            "patch": {"llm_provider": "openai_compat", "llm_backend": "openai_compat"},
        },
    ]

    active_id = _active_id(config)
    recommended = next((item["id"] for item in candidates if item["ready"]), "water")
    active_model = (
        (water_loaded if water_up else config.water_model)
        if active_id == "water"
        else config.ollama_model
        if active_id == "ollama"
        else config.gemini_model
        if active_id == "gemini"
        else (config.llm_model or "")
    )
    presets = [
        {"id": p.id, "name": p.name, "local": p.local, "default_model": p.default_model}
        for p in load_presets()
    ]
    return {
        "active_id": active_id,
        "active_model": active_model,
        "active_effort": config.llm_reasoning_effort or "low",
        "active_preset": config.llm_preset or "openai",
        "keyring_available": keyring_available(),
        "recommended_id": recommended,
        "providers": candidates,
        "presets": presets,
    }


def _acp_options(agent_id: str) -> tuple[list[dict[str, str]], dict[str, str], str]:
    models: list[dict[str, str]] = []
    efforts: list[dict[str, str]] = []
    current = {"model": "", "effort": ""}
    spec = offline_agent_spec(agent_id)
    if spec is None or not spec.command:
        return models, current, f"Unknown ACP agent {agent_id}"
    if resolve_agent_binary(spec.command[0]) is None:
        return models, current, f"{spec.command[0]} is not installed on this machine."

    client = AcpClient(spec.command, timeout=12.0)
    try:
        client.start()
        client.initialize()
        client.new_session()
        for option in client.config_options:
            option_id = str(option.get("id", ""))
            category = str(option.get("category", ""))
            values = [item for item in (option.get("options") or []) if isinstance(item, dict)]
            entries = [
                {"value": str(item.get("value", "")), "name": str(item.get("name", item.get("value", "")))}
                for item in values
                if item.get("value")
            ]
            if category == "model" or option_id == "model":
                current["model"] = str(option.get("currentValue", ""))
                models = entries
            elif category == "thought_level" or option_id in (
                "thought_level",
                "effort",
                "reasoning_effort",
            ):
                current["effort"] = str(option.get("currentValue", ""))
                efforts = entries
        if not models and client.available_models:
            models = [
                {"value": str(item.get("modelId", "")), "name": str(item.get("name", item.get("modelId", "")))}
                for item in client.available_models
                if item.get("modelId")
            ]
    except Exception as exc:
        return models, current, str(exc)
    finally:
        client.close()
    return models, current, ""


def _openai_model_list(payload: Any) -> list[dict[str, str]]:
    return [
        {"value": str(item["id"]), "name": str(item["id"])}
        for item in (payload.get("data") or [])
        if isinstance(item, dict) and item.get("id")
    ]


def _local_models(base_url: str, *, timeout: float = 2.0) -> list[dict[str, str]]:
    response = httpx.get(f"{base_url.rstrip('/')}/models", timeout=timeout)
    if response.status_code != 200:
        raise RuntimeError(f"HTTP {response.status_code}")
    return _openai_model_list(response.json())


def _gemini_models(api_key: str | None, *, timeout: float = 3.0) -> list[dict[str, str]]:
    """Fetch live Gemini generateContent models when a key is configured; merge with curated defaults."""
    merged: list[dict[str, str]] = []
    seen: set[str] = set()
    if api_key:
        try:
            response = httpx.get(
                "https://generativelanguage.googleapis.com/v1beta/models",
                params={"key": api_key, "pageSize": "100"},
                timeout=timeout,
            )
            if response.status_code == 200:
                for item in response.json().get("models") or []:
                    if not isinstance(item, dict):
                        continue
                    methods = item.get("supportedGenerationMethods") or []
                    if "generateContent" not in methods:
                        continue
                    raw_name = str(item.get("name") or "")
                    model_id = raw_name.removeprefix("models/").strip()
                    if not model_id or "gemini" not in model_id.lower():
                        continue
                    if any(skip in model_id.lower() for skip in ("embedding", "aqa", "imagen", "veo", "tts")):
                        continue
                    if model_id in seen:
                        continue
                    seen.add(model_id)
                    display = str(item.get("displayName") or model_id).strip()
                    merged.append({"value": model_id, "name": f"{display} ({model_id})" if display != model_id else model_id})
        except Exception:
            pass
    for item in _GEMINI_MODELS:
        if item["value"] not in seen:
            seen.add(item["value"])
            merged.append(dict(item))
    return merged


def provider_options(preset_id: str, config: AppConfig) -> dict[str, Any]:
    """Probe one picker entry for models and reasoning efforts; never raises."""
    models: list[dict[str, str]] = []
    efforts: list[dict[str, str]] = []
    current_model = ""
    current_effort = ""
    error = ""

    if preset_id == "water":
        current_model = config.water_model
        try:
            items = WaterProvider(config.water_model, base_url=config.water_url).list_models()
            models = [{"value": str(item["id"]), "name": str(item["id"])} for item in items]
        except Exception as exc:
            error = f"Water not reachable at {config.water_url} ({exc})"
            models = [{"value": config.water_model, "name": config.water_model}]
    elif preset_id.startswith("acp:"):
        models, current, error = _acp_options(preset_id.split(":", 1)[1])
        current_model, current_effort = current["model"], current["effort"]
    elif preset_id == "ollama":
        current_model = config.ollama_model
        try:
            status = OllamaProvider(config.ollama_model).status()
            models = [{"value": str(name), "name": str(name)} for name in status.extra.get("models") or []]
        except Exception as exc:
            error = str(exc)
    elif preset_id == "lmstudio":
        current_model = config.llm_model
        try:
            models = _local_models(get_preset("lmstudio").base_url)
        except Exception as exc:
            error = f"LM Studio not reachable on 127.0.0.1:1234 ({exc})"
    elif preset_id == "gemini":
        current_model = config.gemini_model
        models = _gemini_models(resolve_api_key("gemini", "GEMINI_API_KEY"))
    else:
        current_model = config.llm_model
        preset = get_preset(config.llm_preset or "openai")
        if preset.local:
            try:
                models = _local_models(preset.base_url)
            except Exception as exc:
                error = str(exc)
        models = models or list(_FALLBACK_MODELS)

    return {
        "id": preset_id,
        "models": models,
        "current_model": current_model,
        "efforts": efforts or list(_FALLBACK_EFFORTS),
        "current_effort": current_effort,
        "error": error,
    }
