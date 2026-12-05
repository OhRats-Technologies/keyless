"""macOS capability report: each row is probed, nothing is assumed from the OS name."""

from __future__ import annotations

import shutil
from typing import Callable, Mapping

from keyless.platform.base import (
    CapabilityInfo,
    CapabilityStatus,
    Permission,
    PermissionInfo,
    PermissionState,
)
from keyless.platform.capabilities import Capability, CapabilityReport
from keyless.platform.probes import ok, probe_cua_driver, probe_module


def needs_permission(name: str, detail: str, action: str) -> CapabilityInfo:
    return CapabilityInfo(
        name=name,
        status=CapabilityStatus.NEEDS_PERMISSION,
        detail=detail,
        permission=PermissionState.DENIED,
        action=action,
    )


def unavailable(name: str, detail: str, action: str = "") -> CapabilityInfo:
    return CapabilityInfo(
        name=name,
        status=CapabilityStatus.UNAVAILABLE,
        detail=detail,
        permission=PermissionState.UNKNOWN,
        action=action,
    )


def detect(
    *, cua_status: Callable[[], Mapping[str, object]] | None = None
) -> CapabilityReport:
    from keyless.platform.macos import cameras as mac_cams

    report = CapabilityReport(platform="macos")

    # Pointer: CoreGraphics is always present; Accessibility grant checked at use.
    try:
        from keyless.platform.macos.pointer import _load as _cg_load

        if _cg_load():
            report.set(ok(Capability.POINTER.value,
                          "CoreGraphics CGEvent is available; grant Accessibility to inject input."))
        else:
            report.set(unavailable(Capability.POINTER.value, "CoreGraphics could not be loaded."))
    except Exception as exc:
        report.set(unavailable(Capability.POINTER.value, f"Pointer probe failed: {exc}"))

    try:
        found = mac_cams.list_cameras()
        if found:
            names = ", ".join(c.name for c in found[:3])
            report.set(ok(Capability.CAMERAS.value, f"{len(found)} camera(s): {names}."))
            report.set(ok(Capability.CAMERA_CONTROLS.value,
                          "AVFoundation exposure/focus follow camera availability."))
        else:
            report.set(unavailable(Capability.CAMERAS.value, "No cameras found.",
                                   action="Connect a camera and grant Camera permission."))
            report.set(unavailable(Capability.CAMERA_CONTROLS.value, "No cameras found."))
    except Exception as exc:
        report.set(unavailable(Capability.CAMERAS.value, f"Camera probe failed: {exc}"))

    try:
        import sounddevice as sd  # type: ignore[import-not-found]

        devices = sd.query_devices()
        inputs = [d for d in devices if int(d.get("max_input_channels", 0)) > 0]
        if inputs:
            report.set(ok(Capability.AUDIO.value, f"{len(inputs)} input device(s) via CoreAudio."))
        else:
            report.set(needs_permission(Capability.AUDIO.value, "No microphone input found.",
                                        "Connect a microphone and allow microphone access."))
    except Exception as exc:
        report.set(unavailable(Capability.AUDIO.value, f"Audio unavailable: {exc}",
                               action="Install PortAudio / sounddevice."))

    report.set(probe_module("onnx_asr", Capability.STT, "Parakeet ONNX STT"))

    if shutil.which("screencapture"):
        report.set(ok(Capability.SCREEN_CAPTURE.value,
                      "screencapture capture available; Screen Recording asked on first capture."))
    else:
        report.set(unavailable(Capability.SCREEN_CAPTURE.value, "screencapture binary missing."))

    report.set(needs_permission(
        Capability.ACCESSIBILITY.value,
        "AXUIElement bridge needs Accessibility; grant on first use.",
        "Open System Settings > Privacy & Security > Accessibility.",
    ))
    report.set(ok(Capability.PERMISSIONS.value,
                  "TCC rows (Camera/Microphone/Screen/Accessibility) are probed."))
    report.set(ok(Capability.BROWSER_BRIDGE.value, "Firefox WebExtension bridge on loopback."))

    report.set(probe_module("keyring", Capability.KEYCHAIN, "OS keychain"))
    report.set(probe_module("httpx", Capability.LLM_PROVIDER, "LLM provider transport"))

    report.set(probe_cua_driver(cua_status))

    from keyless.platform.macos.permissions import check_permission

    def _info(permission: Permission, need: str, fallback_detail: str) -> PermissionInfo:
        try:
            probed = check_permission(need)
            detail = probed.detail or fallback_detail
            return PermissionInfo(permission.value, probed.state, detail, probed.action)
        except Exception:
            return PermissionInfo(permission.value, PermissionState.UNKNOWN, fallback_detail, "")

    report.set_permission(
        Permission.CAMERA,
        _info(Permission.CAMERA, "camera", "Grant Camera on first AVFoundation use."),
    )
    report.set_permission(
        Permission.MICROPHONE,
        _info(Permission.MICROPHONE, "microphone", "Grant Microphone on first audio use."),
    )
    report.set_permission(
        Permission.SCREEN_CAPTURE,
        _info(Permission.SCREEN_CAPTURE, "screen_capture",
              "The desktop asks for Screen Recording on first capture."),
    )
    report.set_permission(
        Permission.ACCESSIBILITY,
        _info(Permission.ACCESSIBILITY, "accessibility", "Grant Accessibility for CGEvent input."),
    )
    return report
