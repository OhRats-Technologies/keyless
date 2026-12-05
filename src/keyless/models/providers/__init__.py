"""Provider adapters: OpenAI-compatible, Ollama, and ACP agents.

One ``Provider`` protocol, one ``ProviderSelection`` union, one
``build_provider`` construction point. Consumers receive a provider and never
touch presets, environment variables, or the ACP registry/client.
"""

from keyless.models.providers.base import (
    Provider,
    ProviderCapabilities,
    ProviderError,
    ProviderState,
    ProviderStatus,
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
    RoleResolution,
    build_provider,
    gaze_vlm_selection,
    resolve_gaze_vlm_role,
    resolve_text_role,
    text_selection,
)

__all__ = [
    "AcpSelection",
    "OllamaProvider",
    "OllamaSelection",
    "OpenAICompatProvider",
    "OpenAICompatSelection",
    "Provider",
    "ProviderCapabilities",
    "ProviderError",
    "ProviderSelection",
    "ProviderState",
    "ProviderStatus",
    "Role",
    "RoleResolution",
    "build_provider",
    "check_provider_for_role",
    "gaze_vlm_selection",
    "resolve_gaze_vlm_role",
    "resolve_text_role",
    "text_selection",
]
