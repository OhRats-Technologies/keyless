"""Provider adapters (D9): OpenAI-compatible, Ollama, and ACP agents."""

from keyless.models.providers.base import (
    Provider,
    ProviderBinding,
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
)

__all__ = [
    "AcpSelection",
    "OllamaProvider",
    "OllamaSelection",
    "OpenAICompatProvider",
    "OpenAICompatSelection",
    "Provider",
    "ProviderBinding",
    "ProviderCapabilities",
    "ProviderError",
    "ProviderSelection",
    "ProviderState",
    "ProviderStatus",
    "Role",
    "check_provider_for_role",
]
