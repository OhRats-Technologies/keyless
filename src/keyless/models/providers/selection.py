"""Typed provider selection, role eligibility, and the one construction point.

A config string resolves to exactly one ``ProviderSelection`` variant, and
``build_provider`` is the only place an adapter is instantiated. Consumers get a
``Provider`` injected; they never read preset ids or environment variables.
"""

from __future__ import annotations

from dataclasses import dataclass

from keyless.config.schema import AppConfig
from keyless.models.providers.acp import AcpProvider
from keyless.models.providers.base import (
    Provider,
    ProviderState,
    Role,
    check_provider_for_role,
)
from keyless.models.d1_system1 import find_d1_python
from keyless.models.providers.mlx_vlm import MlxVlmProvider, resolve_local_mlx_model
from keyless.models.providers.ollama import OllamaProvider
from keyless.models.providers.openai_compat import OpenAICompatProvider
from keyless.models.providers.secrets import resolve_api_key
from keyless.models.providers.water import (
    DEFAULT_WATER_MODEL,
    DEFAULT_WATER_URL,
    WaterProvider,
    probe_water_health,
)


@dataclass(frozen=True)
class WaterSelection:
    model: str = DEFAULT_WATER_MODEL
    base_url: str = DEFAULT_WATER_URL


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


@dataclass(frozen=True)
class MlxVlmSelection:
    model_path: str


ProviderSelection = (
    WaterSelection | OllamaSelection | OpenAICompatSelection | AcpSelection | MlxVlmSelection
)


@dataclass(frozen=True)
class RoleResolution:
    role: Role
    provider: Provider
    reasons: list[str]

    @property
    def eligible(self) -> bool:
        return not self.reasons


def _gemini_key_available() -> bool:
    return bool(resolve_api_key("gemini", "GEMINI_API_KEY"))


def text_selection(
    config: AppConfig,
    *,
    gemini_key_available: bool | None = None,
) -> ProviderSelection:
    """Map the legacy ``llm_provider``/``llm_backend`` strings to one choice."""
    raw = config.llm_provider if (config.llm_provider or "auto") != "auto" else config.llm_backend
    backend = (raw or "auto").strip().lower()
    if backend in ("", "auto"):
        water_health = probe_water_health(config.water_url)
        if water_health is not None:
            loaded = str(water_health.get("loaded_model") or "")
            return WaterSelection(
                model=loaded or config.water_model or DEFAULT_WATER_MODEL,
                base_url=config.water_url,
            )
        if gemini_key_available is None:
            gemini_key_available = _gemini_key_available()
        backend = "gemini" if gemini_key_available else "ollama"
    if backend == "water":
        return WaterSelection(
            model=config.water_model or config.llm_model or DEFAULT_WATER_MODEL,
            base_url=config.water_url,
        )
    if backend == "gemini":
        return OpenAICompatSelection(preset="gemini", model=config.gemini_model)
    if backend == "mlx_vlm":
        local_dir = resolve_local_mlx_model(config.llm_model)
        if local_dir is not None and find_d1_python() is not None:
            return MlxVlmSelection(model_path=str(local_dir))
    if backend in ("openai", "openai_compat"):
        preset = config.llm_preset or "openai"
        model = config.llm_model or ""
        if preset == "lmstudio" and "mlx" in model.lower() and find_d1_python() is not None:
            local_dir = resolve_local_mlx_model(model)
            if local_dir is not None:
                return MlxVlmSelection(model_path=str(local_dir))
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
    if backend == "auto":
        water_health = probe_water_health(config.water_url)
        if water_health is not None and bool(water_health.get("vision", False)):
            loaded = str(water_health.get("loaded_model") or "")
            return WaterSelection(
                model=loaded or config.water_model or DEFAULT_WATER_MODEL,
                base_url=config.water_url,
            )
    if backend == "water":
        return WaterSelection(
            model=config.water_model or config.gaze_vlm_model or DEFAULT_WATER_MODEL,
            base_url=config.water_url,
        )
    if backend == "mlx_vlm":
        local_dir = resolve_local_mlx_model(config.gaze_vlm_model)
        if local_dir is not None and find_d1_python() is not None:
            return MlxVlmSelection(model_path=str(local_dir))
    if backend in ("openai", "openai_compat"):
        if (
            config.gaze_vlm_preset == "lmstudio"
            and "mlx" in (config.gaze_vlm_model or "").lower()
            and find_d1_python() is not None
        ):
            local_dir = resolve_local_mlx_model(config.gaze_vlm_model)
            if local_dir is not None:
                return MlxVlmSelection(model_path=str(local_dir))
        return OpenAICompatSelection(preset=config.gaze_vlm_preset, model=config.gaze_vlm_model)
    if backend == "acp":
        return AcpSelection(
            agent_id=config.acp_agent_id,
            model=config.llm_model,
            reasoning_effort=config.llm_reasoning_effort,
        )
    return OllamaSelection(model=config.gaze_vlm_model)


def build_provider(selection: ProviderSelection) -> Provider:
    """Build one provider from a typed selection; the only construction site."""
    if isinstance(selection, WaterSelection):
        return WaterProvider(selection.model, base_url=selection.base_url)
    if isinstance(selection, MlxVlmSelection):
        return MlxVlmProvider(selection.model_path)
    if isinstance(selection, OllamaSelection):
        return OllamaProvider(selection.model)
    if isinstance(selection, OpenAICompatSelection):
        return OpenAICompatProvider(selection.preset, selection.model)
    return AcpProvider.for_agent(
        selection.agent_id,
        model=selection.model,
        reasoning_effort=selection.reasoning_effort,
    )


def resolve_text_role(config: AppConfig) -> RoleResolution:
    selection = text_selection(config)
    provider = build_provider(selection)

    if isinstance(selection, OllamaSelection):
        status = provider.status()
        if status.state is ProviderState.MODEL_MISSING:
            available = [str(name) for name in status.extra.get("models") or []]
            if config.gaze_vlm_model and config.gaze_vlm_model in available:
                provider = OllamaProvider(config.gaze_vlm_model)
            elif available:
                provider = OllamaProvider(available[0])

    return RoleResolution(Role.TEXT_LLM, provider, check_provider_for_role(provider, Role.TEXT_LLM))


def resolve_gaze_vlm_role(config: AppConfig) -> RoleResolution:
    provider = build_provider(gaze_vlm_selection(config))
    reasons = check_provider_for_role(
        provider,
        Role.GAZE_VLM,
        remote_vlm_consent=config.gaze_vlm_remote_consent,
    )
    return RoleResolution(Role.GAZE_VLM, provider, reasons)
