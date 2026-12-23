"""Per-OS dispatch: shared code imports from here, never from linux/macos directly.

Only Linux and macOS have implementations. Every other host raises
``NotSupportedError`` naming the capability, so an unsupported platform is
reported honestly instead of silently running another OS's code.
"""

from __future__ import annotations

import logging
import sys
from typing import Any, Callable

from keyless.platform.base import NotSupportedError

logger = logging.getLogger(__name__)

SUPPORTED_HOSTS: tuple[str, ...] = ("linux", "macos")


def current_host(platform_name: str | None = None) -> str:
    """Normalise ``sys.platform`` (or an explicit name) to a host id."""
    name = platform_name or sys.platform
    if name.startswith("linux"):
        return "linux"
    if name == "darwin":
        return "macos"
    if name.startswith("win"):
        return "windows"
    return name


def _require_host(host: str, capability: str) -> None:
    if host not in SUPPORTED_HOSTS:
        raise NotSupportedError(
            f"{capability} is not implemented on {host} "
            f"(supported hosts: {', '.join(SUPPORTED_HOSTS)})"
        )


def _os_module(host: str, name: str, capability: str):  # type: ignore[no-untyped-def]
    _require_host(host, capability)
    if host == "macos":
        from keyless.platform.macos import cameras, display, screen
    else:
        from keyless.platform.linux import cameras, display, screen

    return {"cameras": cameras, "display": display, "screen": screen}[name]


def get_display_layout(platform_name: str | None = None):  # type: ignore[no-untyped-def]
    host = current_host(platform_name)
    return _os_module(host, "display", "display layout").get_display_layout()


def list_cameras(platform_name: str | None = None):  # type: ignore[no-untyped-def]
    host = current_host(platform_name)
    return _os_module(host, "cameras", "camera enumeration").list_cameras()


def resolve_camera_config(
    requested_mode: str,
    cam1: str,
    cam2: str,
    platform_name: str | None = None,
    **kwargs,  # type: ignore[no-untyped-def]
):
    host = current_host(platform_name)
    module = _os_module(host, "cameras", "camera configuration")
    return module.resolve_camera_config(requested_mode, cam1, cam2, **kwargs)


def monitor_at_point(layout, x: float, y: float, platform_name: str | None = None):  # type: ignore[no-untyped-def]
    host = current_host(platform_name)
    return _os_module(host, "screen", "monitor hit testing").monitor_at_point(layout, x, y)


def pointer_position() -> tuple[float, float] | None:
    """Read the real OS pointer without moving it, where the host supports it."""
    if current_host() != "macos":
        return None
    try:
        from keyless.platform.macos.pointer import macOSPointerBackend

        x, y = macOSPointerBackend()._current_position()
        return float(x), float(y)
    except Exception:
        return None


def _cua_status() -> Any:
    # Lazy: the pinned binary's receipts belong to the models layer, so the app
    # may inject a checker instead of this default.
    from keyless.platform.cua import runtime as runtimes

    return runtimes.status()


def create_pointer_backend(
    layout_width: int,
    layout_height: int,
    action_backend: str = "native",
    platform_name: str | None = None,
    *,
    cua_status: Callable[[], Any] | None = None,
):  # type: ignore[no-untyped-def]
    host = current_host(platform_name)
    if action_backend == "cua":
        from keyless.platform.cua.driver import CuaDriverManager
        from keyless.platform.cua.pointer import CuaDriverPointerBackend

        native = _native_pointer_backend(host, layout_width, layout_height)
        try:
            info = (cua_status or _cua_status)()
            if not info.get("ready"):
                version = info.get("version", "pinned")
                raise NotImplementedError(
                    f"cua-driver {version} not downloaded "
                    f"(run `keyless models download cua-driver`)."
                )
            return CuaDriverPointerBackend(native, CuaDriverManager())
        except Exception as exc:
            logger.warning("cua action backend unavailable, staying native: %s", exc)
            return native
    return _native_pointer_backend(host, layout_width, layout_height)


def _native_pointer_backend(host: str, layout_width: int, layout_height: int):  # type: ignore[no-untyped-def]
    _require_host(host, "pointer control")
    if host == "macos":
        from keyless.platform.macos.pointer import macOSPointerBackend

        return macOSPointerBackend()
    import os

    if os.access("/dev/uinput", os.W_OK):
        from keyless.platform.linux.pointer import UInputManager

        return UInputManager(layout_width, layout_height)

    from keyless.platform.linux.portal_pointer import (
        PortalPointerBackend,
        portal_remote_desktop_available,
    )

    if portal_remote_desktop_available():
        return PortalPointerBackend(layout_width, layout_height)

    from keyless.platform.linux.pointer import UInputManager

    return UInputManager(layout_width, layout_height)
