"""OS keychain storage for provider credentials (never in settings or logs)."""

from __future__ import annotations

import importlib.util
import logging
import os

logger = logging.getLogger(__name__)

KEYRING_SERVICE = "keyless"


class Secret:
    """A credential whose repr and str never reveal the value.

    Providers hold a ``Secret`` instead of a bare string so an accidental
    ``repr``, ``str`` or log record cannot leak the credential.
    """

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __bool__(self) -> bool:
        return bool(self._value)

    def __repr__(self) -> str:
        return "Secret(<redacted>)"

    def __str__(self) -> str:
        return "<redacted>"

    def __reduce__(self):
        raise TypeError("Secrets are not serializable.")


def keyring_available() -> bool:
    return importlib.util.find_spec("keyring") is not None


def _keyring():
    import keyring

    return keyring


def get_secret(provider_id: str) -> str | None:
    if not keyring_available():
        return None
    try:
        return _keyring().get_password(KEYRING_SERVICE, provider_id) or None
    except Exception as exc:  # keyring backends raise backend-specific errors
        # Backend errors can echo the stored value; log only the type.
        logger.warning(
            "Could not read keychain entry for %s (%s).",
            provider_id,
            type(exc).__name__,
        )
        return None


def set_secret(provider_id: str, secret: str) -> None:
    if not secret:
        delete_secret(provider_id)
        return
    if not keyring_available():
        raise RuntimeError("The OS keychain is unavailable; install the keyring backend.")
    _keyring().set_password(KEYRING_SERVICE, provider_id, secret)


def delete_secret(provider_id: str) -> None:
    if not keyring_available():
        return
    try:
        _keyring().delete_password(KEYRING_SERVICE, provider_id)
    except Exception:
        return


def resolve_api_key(provider_id: str, env_var: str = "") -> str | None:
    """Keychain first, then the documented environment variable fallback."""
    secret = get_secret(provider_id)
    if secret:
        return secret
    if env_var:
        value = os.environ.get(env_var)
        if value:
            return value
    return None
