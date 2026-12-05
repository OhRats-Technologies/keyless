"""Contract: provider credentials never leak through repr, str, or serialization."""

from __future__ import annotations

import pickle

import pytest

from keyless.models.providers.openai_compat import OpenAICompatProvider
from keyless.models.providers.secrets import Secret

VALUE = "sk-contract-secret"


def test_secret_reveals_only_through_reveal() -> None:
    secret = Secret(VALUE)
    assert secret.reveal() == VALUE
    assert bool(secret)
    assert VALUE not in repr(secret)
    assert VALUE not in str(secret)


def test_secret_refuses_serialization() -> None:
    with pytest.raises(TypeError):
        pickle.dumps(Secret(VALUE))


def test_provider_repr_redacts_an_explicit_key() -> None:
    provider = OpenAICompatProvider("openai", "gpt-4o-mini", api_key=VALUE)
    assert provider.api_key == VALUE
    assert VALUE not in repr(provider)
