"""Typed provider selection: config strings resolve to one explicit choice."""

from __future__ import annotations

import os
from dataclasses import dataclass

from keyless.config.schema import AppConfig
from keyless.models.providers.secrets import get_secret


@dataclass(frozen=True)
class OllamaSelection:
    model: str


@dataclass(frozen=True)
class OpenAICompatSelection:
    preset: str
    model: str = ""


@dataclass(frozen=True)
class AcpSelection:
    agent_id: str
    model: str = ""
    reasoning_effort: str = ""


ProviderSelection = OllamaSelection | OpenAICompatSelection | AcpSelection


def _gemini_key_available() -> bool:
    return bool(os.environ.get("GEMINI_API_KEY") or get_secret("gemini"))


def text_selection(
    config: AppConfig,
    *,
    gemini_key_available: bool | None = None,
) -> ProviderSelection:
    """Map the legacy ``llm_provider``/``llm_backend`` strings to one choice."""
    raw = config.llm_provider if (config.llm_provider or "auto") != "auto" else config.llm_backend
    backend = (raw or "auto").strip().lower()
    if backend in ("", "auto"):
        if gemini_key_available is None:
            gemini_key_available = _gemini_key_available()
        backend = "gemini" if gemini_key_available else "ollama"
    if backend == "gemini":
        return OpenAICompatSelection(preset="gemini", model=config.gemini_model)
    if backend in ("openai", "openai_compat"):
        preset = config.llm_preset or "openai"
        model = config.llm_model or ""
        if preset == "ollama_openai" and not model:
            model = config.gaze_vlm_model or config.ollama_model or "gemma4:e4b"
        return OpenAICompatSelection(preset=preset, model=model)
    if backend == "acp":
        return AcpSelection(
            agent_id=config.acp_agent_id,
            model=config.llm_model,
            reasoning_effort=config.llm_reasoning_effort,
        )
    return OllamaSelection(model=config.llm_model or config.ollama_model)


def gaze_vlm_selection(config: AppConfig) -> ProviderSelection:
    backend = (config.gaze_vlm_provider or "auto").strip().lower()
    if backend in ("openai", "openai_compat"):
        return OpenAICompatSelection(preset=config.gaze_vlm_preset, model=config.gaze_vlm_model)
    if backend == "acp":
        return AcpSelection(
            agent_id=config.acp_agent_id,
            model=config.llm_model,
            reasoning_effort=config.llm_reasoning_effort,
        )
    return OllamaSelection(model=config.gaze_vlm_model)
