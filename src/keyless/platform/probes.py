"""Linux (and provider-neutral) capability probes.

Each probe is a pure-ish function of the host it inspects; ``detect_linux``
assembles them into the shared report. No probe imports a higher layer: the
cua-driver readiness check is injected by the app (``cua_status``).
"""

from __future__ import annotations

import importlib.util
import os
import shutil
from pathlib import Path
from typing import Any, Callable, Mapping

from keyless.platform.base import (
    CapabilityInfo,
    CapabilityStatus,
    Permission,
    PermissionInfo,
    PermissionState,
)
from keyless.platform.capabilities import Capability, CapabilityReport


def ok(name: str, detail: str = "") -> CapabilityInfo:
    return CapabilityInfo(name=name, status=CapabilityStatus.AVAILABLE, detail=detail)


def bad(
    name: str,
    detail: str,
    *,
    permission: PermissionState | None = None,
    action: str = "",
) -> CapabilityInfo:
    status = (
        CapabilityStatus.NEEDS_PERMISSION
        if permission in (PermissionState.DENIED, PermissionState.NEEDS_RESTART)
        else CapabilityStatus.UNAVAILABLE
    )
    return CapabilityInfo(
        name=name,
        status=status,
        detail=detail,
        permission=permission,
        action=action,
    )


def _readable_input_devices() -> list[str]:
    return [p for p in sorted(Path("/dev/input").glob("event*")) if os.access(p, os.R_OK)]


def probe_pointer(device: Path = Path("/dev/uinput")) -> CapabilityInfo:
    if device.exists() and os.access(device, os.W_OK):
        return ok(Capability.POINTER.value, "/dev/uinput is writable.")
    from keyless.platform.linux.portal_pointer import portal_remote_desktop_available

    if portal_remote_desktop_available():
        return ok(
            Capability.POINTER.value,
            "XDG RemoteDesktop portal available (no udev rules or root required).",
        )
    if not device.exists():
        return bad(
            Capability.POINTER.value,
            "XDG RemoteDesktop portal is unavailable and /dev/uinput is missing.",
            permission=PermissionState.DENIED,
            action="Enable xdg-desktop-portal or install the optional uinput udev rule.",
        )
    return bad(
        Capability.POINTER.value,
        "XDG RemoteDesktop portal is unavailable and /dev/uinput is not writable.",
        permission=PermissionState.DENIED,
        action="Start xdg-desktop-portal or run `sudo ./scripts/setup_uinput_udev.sh`.",
    )


def probe_hotkeys(input_root: Path = Path("/dev/input")) -> CapabilityInfo:
    readable = [
        p for p in sorted(input_root.glob("event*")) if os.access(p, os.R_OK)
    ]
    if not readable:
        return bad(
            Capability.HOTKEY.value,
            "No /dev/input/event* device is readable; push-to-talk cannot see keys.",
            permission=PermissionState.DENIED,
            action="Add the user to the input group, then sign in again.",
        )
    return ok(Capability.HOTKEY.value, f"{len(readable)} readable input device(s).")


def probe_cameras(root: Path = Path("/dev/v4l/by-id")) -> CapabilityInfo:
    by_id = sorted(root.glob("*-video-index0")) if root.exists() else []
    if not by_id:
        videos = sorted(Path("/dev").glob("video*"))
        if videos:
            return CapabilityInfo(
                name=Capability.CAMERAS.value,
                status=CapabilityStatus.DEGRADED,
                detail=(
                    f"{len(videos)} camera node(s), but no stable /dev/v4l/by-id identity; "
                    "choose cameras explicitly."
                ),
            )
        return bad(Capability.CAMERAS.value, "No camera devices found.")
    if len(by_id) < 2:
        return CapabilityInfo(
            name=Capability.CAMERAS.value,
            status=CapabilityStatus.AVAILABLE,
            detail=f"One stable camera found ({by_id[0].name}); mono gaze is available, stereo needs two.",
        )
    return ok(Capability.CAMERAS.value, f"{len(by_id)} stable cameras found.")


def probe_audio(sounddevice_module: object | None = None) -> CapabilityInfo:
    try:
        sd = sounddevice_module
        if sd is None:
            import sounddevice as sd  # type: ignore[no-redef]
        devices = sd.query_devices()  # type: ignore[attr-defined]
    except Exception as exc:  # sounddevice raises PortAudioError et al.
        return bad(
            Capability.AUDIO.value,
            f"Audio devices are unavailable: {exc}",
            action="Install PortAudio/PipeWire support.",
        )
    inputs = [d for d in devices if int(d.get("max_input_channels", 0)) > 0]
    if not inputs:
        return bad(
            Capability.AUDIO.value,
            "No microphone input was found.",
            permission=PermissionState.DENIED,
            action="Connect a microphone and allow microphone access.",
        )
    names = ", ".join(str(d.get("name", "capture")) for d in inputs[:3])
    return ok(Capability.AUDIO.value, f"{len(inputs)} input device(s): {names}.")


def probe_screen(
    env: Mapping[str, str] | None = None, *, has_gdbus: bool | None = None
) -> CapabilityInfo:
    environ = os.environ if env is None else env
    session = environ.get("XDG_SESSION_TYPE", "unknown")
    gdbus = shutil.which("gdbus") is not None if has_gdbus is None else has_gdbus
    if not gdbus:
        return bad(
            Capability.SCREEN_CAPTURE.value,
            "gdbus is missing; GNOME Shell and portal screen capture are unavailable.",
            action="Install glib2/gdbus.",
        )
    return ok(
        Capability.SCREEN_CAPTURE.value,
        f"{session} session; permission is checked on the first capture.",
    )


def probe_accessibility(python_bin: str = "/usr/bin/python3") -> CapabilityInfo:
    if not Path(python_bin).exists():
        return bad(
            Capability.ACCESSIBILITY.value,
            f"{python_bin} is missing; the AT-SPI bridge cannot start.",
            action="Install python3-gi and gir1.2-atspi-2.0.",
        )
    # The bridge runs under system python, which has gi even when the app venv does not.
    return ok(Capability.ACCESSIBILITY.value, f"AT-SPI bridge runtime: {python_bin}.")


def probe_module(module: str, capability: Capability, label: str) -> CapabilityInfo:
    if importlib.util.find_spec(module) is None:
        return bad(capability.value, f"{label} is not installed ({module}).")
    return ok(capability.value, f"{label} is installed.")


def _model_cua_status() -> Mapping[str, Any]:
    # The pinned binary lives in the models layer; the app may inject this
    # instead. Kept lazy so platform stays importable without models.
    from keyless.platform.cua import runtime as runtimes

    return runtimes.status()


def probe_cua_driver(
    status: Callable[[], Mapping[str, Any]] | None = None,
) -> CapabilityInfo:
    """Probe the pinned cua-driver runtime (no process is spawned).

    Available when ``keyless models download cua-driver`` has fetched and
    verified the pinned binary; otherwise unavailable with the download as
    the one action. Upgrading the driver is a version + hash bump in
    ``keyless.platform.cua.runtime``, never platform-code maintenance.
    """
    try:
        info = (status or _model_cua_status)()
    except Exception as exc:
        return bad(Capability.CUA_DRIVER.value, f"cua-driver probe failed: {exc}")
    if info.get("ready"):
        return ok(
            Capability.CUA_DRIVER.value,
            f"cua-driver {info.get('version')} verified ({info.get('target')}).",
        )
    return CapabilityInfo(
        name=Capability.CUA_DRIVER.value,
        status=CapabilityStatus.UNAVAILABLE,
        detail="Pinned cua-driver binary not downloaded; discrete actions stay native.",
        action="Run `keyless models download cua-driver`.",
    )


def permission_from_capability(info: CapabilityInfo) -> PermissionState:
    if info.status is CapabilityStatus.AVAILABLE:
        return PermissionState.GRANTED
    if info.status is CapabilityStatus.DEGRADED:
        return PermissionState.UNKNOWN
    return info.permission or PermissionState.UNKNOWN


def detect_linux(
    *,
    env: Mapping[str, str] | None = None,
    sounddevice_module: object | None = None,
    cua_status: Callable[[], Mapping[str, Any]] | None = None,
) -> CapabilityReport:
    """Probe a Linux desktop and assemble the capability report."""
    pointer = probe_pointer()
    hotkeys = probe_hotkeys()
    cameras = probe_cameras()
    audio = probe_audio(sounddevice_module)
    screen = probe_screen(env)

    report = CapabilityReport(platform="linux")
    report.set(pointer)
    report.set(hotkeys)
    report.set(cameras)
    report.set(
        CapabilityInfo(
            name=Capability.CAMERA_CONTROLS.value,
            status=cameras.status,
            detail="V4L2 exposure/gain controls follow camera availability.",
        )
    )
    report.set(audio)
    report.set(probe_module("onnx_asr", Capability.STT, "Parakeet ONNX STT"))
    report.set(screen)
    report.set(probe_accessibility())
    report.set(ok(Capability.PERMISSIONS.value, "udev, input groups, microphone, and screen capture are probed."))
    report.set(ok(Capability.BROWSER_BRIDGE.value, "Optional browser WebExtension bridge on loopback."))
    report.set(probe_module("keyring", Capability.KEYCHAIN, "OS keychain"))
    report.set(probe_module("httpx", Capability.LLM_PROVIDER, "LLM provider transport"))
    report.set(probe_cua_driver(cua_status))

    report.set_permission(
        Permission.MICROPHONE,
        PermissionInfo(
            Permission.MICROPHONE.value,
            permission_from_capability(audio),
            audio.detail,
            audio.action,
        ),
    )
    report.set_permission(
        Permission.SCREEN_CAPTURE,
        PermissionInfo(
            Permission.SCREEN_CAPTURE.value,
            PermissionState.UNKNOWN,
            screen.detail,
            "The desktop asks for screen access on the first capture.",
        ),
    )
    return report


__all__ = [
    "bad",
    "detect_linux",
    "ok",
    "permission_from_capability",
    "probe_accessibility",
    "probe_audio",
    "probe_cameras",
    "probe_cua_driver",
    "probe_hotkeys",
    "probe_module",
    "probe_pointer",
    "probe_screen",
]
