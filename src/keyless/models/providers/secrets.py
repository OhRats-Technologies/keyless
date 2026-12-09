"""OS keychain storage for provider credentials (never in settings or logs)."""

from __future__ import annotations

import importlib.util
import logging
import os
import threading
import time

logger = logging.getLogger(__name__)

KEYRING_SERVICE = "keyless"
_CACHE_TTL_S = 30.0
_KEYRING_TIMEOUT_S = 0.5

_cache_lock = threading.Lock()
_secret_cache: dict[str, tuple[float, str | None]] = {}


class Secret:
    """A credential whose repr and str never reveal the value."""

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


def _invalidate_cache(provider_id: str) -> None:
    with _cache_lock:
        _secret_cache.pop(provider_id, None)


def get_secret(provider_id: str, *, timeout_s: float = _KEYRING_TIMEOUT_S) -> str | None:
    if not keyring_available():
        return None
    now = time.monotonic()
    with _cache_lock:
        cached = _secret_cache.get(provider_id)
        if cached is not None and (now - cached[0]) < _CACHE_TTL_S:
            return cached[1]

    result: list[str | None] = [None]
    done = threading.Event()

    def _read() -> None:
        try:
            result[0] = _keyring().get_password(KEYRING_SERVICE, provider_id) or None
        except Exception as exc:
            logger.warning(
                "Could not read keychain entry for %s (%s).",
                provider_id,
                type(exc).__name__,
            )
            result[0] = None
        finally:
            done.set()

    thread = threading.Thread(target=_read, name="keyless-keyring-read", daemon=True)
    thread.start()
    if not done.wait(timeout=max(0.05, float(timeout_s))):
        logger.warning("Keychain lookup for %s timed out after %.2fs.", provider_id, timeout_s)
        with _cache_lock:
            _secret_cache[provider_id] = (now, None)
        return None

    value = result[0]
    with _cache_lock:
        _secret_cache[provider_id] = (now, value)
    return value


def set_secret(provider_id: str, secret: str) -> None:
    _invalidate_cache(provider_id)
    if not secret:
        delete_secret(provider_id)
        return
    if not keyring_available():
        raise RuntimeError("The OS keychain is unavailable; install the keyring backend.")
    _keyring().set_password(KEYRING_SERVICE, provider_id, secret)
    with _cache_lock:
        _secret_cache[provider_id] = (time.monotonic(), secret)


def delete_secret(provider_id: str) -> None:
    _invalidate_cache(provider_id)
    if not keyring_available():
        return
    try:
        _keyring().delete_password(KEYRING_SERVICE, provider_id)
    except Exception:
        return


def resolve_api_key(provider_id: str, env_var: str = "") -> str | None:
    """Environment variable or OS keychain (never blocks the UI)."""
    if env_var:
        env_val = os.environ.get(env_var)
        if env_val:
            return env_val
    return get_secret(provider_id)
