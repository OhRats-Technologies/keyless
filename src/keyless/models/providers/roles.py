"""Bind providers to the text-LLM and gaze-VLM roles with capability checks."""

from __future__ import annotations

from dataclasses import dataclass

from keyless.config.schema import AppConfig
from keyless.models.providers.acp import AcpProvider
from keyless.models.providers.acp_registry import fetch_registry
from keyless.models.providers.base import (
    Provider,
    ProviderState,
    Role,
    check_provider_for_role,
)
from keyless.models.providers.ollama import OllamaProvider
from keyless.models.providers.openai_compat import OpenAICompatProvider
from keyless.models.providers.selection import (
    AcpSelection,
    OllamaSelection,
    OpenAICompatSelection,
    ProviderSelection,
    gaze_vlm_selection,
    text_selection,
)


@dataclass
class RoleResolution:
    role: Role
    provider: Provider
    reasons: list[str]

    @property
    def eligible(self) -> bool:
        return not self.reasons


def _acp(
    agent_id: str,
    *,
    model: str = "",
    reasoning_effort: str = "",
    timeout: float = 180.0,
) -> AcpProvider:
    specs = fetch_registry()
    spec = next((item for item in specs if item.id == agent_id), None)
    if spec is None:
        raise KeyError(f"ACP agent {agent_id!r} is not in the registry.")
    return AcpProvider(spec, model=model, reasoning_effort=reasoning_effort, timeout=timeout)


def build_provider(selection: ProviderSelection) -> Provider:
    """Build one provider from a typed selection; the only construction site."""
    if isinstance(selection, OllamaSelection):
        return OllamaProvider(selection.model)
    if isinstance(selection, OpenAICompatSelection):
        return OpenAICompatProvider(selection.preset, selection.model)
    return _acp(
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
