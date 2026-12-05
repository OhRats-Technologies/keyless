"""Contract tests for capability probes, the shared report, and platform layering."""

from __future__ import annotations

import ast
import importlib.util
import os
from pathlib import Path

import pytest

from keyless.platform.base import (
    CapabilityInfo,
    CapabilityStatus,
    Permission,
    PermissionInfo,
    PermissionState,
)
from keyless.platform.capabilities import (
    Capability,
    CapabilityReport,
    detect_capabilities,
    unavailable_report,
)
from keyless.platform.probes import (
    detect_linux,
    probe_audio,
    probe_cameras,
    probe_cua_driver,
    probe_hotkeys,
    probe_pointer,
    probe_screen,
)


class _FakeSoundDevice:
    def __init__(self, devices: list[dict[str, object]]) -> None:
        self._devices = devices

    def query_devices(self) -> list[dict[str, object]]:
        return self._devices


class _BrokenSoundDevice:
    def query_devices(self) -> list[dict[str, object]]:
        raise RuntimeError("PortAudio unavailable")


PLATFORM_ROOT = Path(__file__).resolve().parents[2] / "src" / "keyless" / "platform"


def _owned_platform_files() -> list[Path]:
    """Platform files outside the cursor slice (``cua/`` and ``pointer_mode.py``)."""
    files = []
    for path in sorted(PLATFORM_ROOT.rglob("*.py")):
        relative = path.relative_to(PLATFORM_ROOT)
        if relative.parts[0] == "cua" or relative == Path("macos/pointer_mode.py"):
            continue
        files.append(path)
    return files


def test_pointer_probe_reports_missing_device(tmp_path: Path) -> None:
    info = probe_pointer(tmp_path / "missing-uinput")
    assert info.status is CapabilityStatus.NEEDS_PERMISSION
    assert info.permission is PermissionState.DENIED
    assert "missing" in info.detail


def test_pointer_probe_reports_write_access(tmp_path: Path) -> None:
    device = tmp_path / "uinput"
    device.touch()
    assert probe_pointer(device).status is CapabilityStatus.AVAILABLE

    device.chmod(0o444)
    if os.access(device, os.W_OK):
        # Running as a user that bypasses permission bits (e.g. root).
        return
    denied = probe_pointer(device)
    assert denied.status is CapabilityStatus.NEEDS_PERMISSION
    assert "cannot write" in denied.detail


def test_camera_probe_degrades_to_one_camera(tmp_path: Path) -> None:
    root = tmp_path / "by-id"
    root.mkdir()
    (root / "usb-cam-a-video-index0").touch()
    one = probe_cameras(root)
    assert one.status is CapabilityStatus.AVAILABLE
    assert "mono gaze is available" in one.detail

    (root / "usb-cam-b-video-index0").touch()
    assert probe_cameras(root).status is CapabilityStatus.AVAILABLE


def test_audio_probe_uses_injected_sounddevice() -> None:
    good = probe_audio(_FakeSoundDevice([{"name": "USB Mic", "max_input_channels": 1}]))
    assert good.status is CapabilityStatus.AVAILABLE
    assert "USB Mic" in good.detail

    none = probe_audio(_FakeSoundDevice([{"name": "Speakers", "max_input_channels": 0}]))
    assert none.status is CapabilityStatus.NEEDS_PERMISSION

    broken = probe_audio(_BrokenSoundDevice())
    assert broken.status is CapabilityStatus.UNAVAILABLE
    assert "PortAudio" in broken.detail


def test_hotkey_probe_does_not_assume_devices(tmp_path: Path) -> None:
    info = probe_hotkeys(tmp_path)
    assert info.status is CapabilityStatus.NEEDS_PERMISSION
    assert info.permission is PermissionState.DENIED


def test_screen_probe_reports_missing_gdbus() -> None:
    info = probe_screen({"XDG_SESSION_TYPE": "wayland"}, has_gdbus=False)
    assert info.status is CapabilityStatus.UNAVAILABLE
    assert "gdbus" in info.detail


def test_cua_probe_is_injectable_and_never_spawns_a_process() -> None:
    ready = probe_cua_driver(lambda: {"ready": True, "version": "1.2.3", "target": "aarch64"})
    assert ready.status is CapabilityStatus.AVAILABLE
    assert "1.2.3" in ready.detail

    missing = probe_cua_driver(lambda: {"ready": False})
    assert missing.status is CapabilityStatus.UNAVAILABLE
    assert "download cua-driver" in missing.action

    broken = probe_cua_driver(lambda: (_ for _ in ()).throw(RuntimeError("no store")))
    assert broken.status is CapabilityStatus.UNAVAILABLE
    assert "no store" in broken.detail


def test_linux_report_covers_every_capability_with_typed_enums() -> None:
    report = detect_linux(
        sounddevice_module=_FakeSoundDevice([{"name": "Mic", "max_input_channels": 1}])
    )
    assert set(report.items) == {capability.value for capability in Capability}
    for info in report.items.values():
        assert info.status in CapabilityStatus
        assert Capability(info.name) is not None
    assert set(report.permissions) <= {permission.value for permission in Permission}
    assert Permission.MICROPHONE.value in report.permissions


def test_macos_report_probes_real_backends_without_input_monitoring() -> None:
    report = detect_capabilities(platform_name="darwin")
    assert report.platform == "macos"
    assert report.get(Capability.POINTER) is not None
    assert report.status(Capability.POINTER) in (
        CapabilityStatus.AVAILABLE,
        CapabilityStatus.NEEDS_PERMISSION,
        CapabilityStatus.UNAVAILABLE,
    )
    assert set(report.permissions) == {
        Permission.CAMERA.value,
        Permission.MICROPHONE.value,
        Permission.SCREEN_CAPTURE.value,
        Permission.ACCESSIBILITY.value,
    }
    assert "hotkey" not in report.items


def test_onboarding_never_asks_for_input_monitoring() -> None:
    from keyless.platform.macos.permissions import EYE_SETUP_STEPS

    assert EYE_SETUP_STEPS == ("camera", "microphone", "accessibility")
    assert "input_monitoring" not in EYE_SETUP_STEPS
    assert all(Permission(step) for step in EYE_SETUP_STEPS)


@pytest.mark.parametrize("host", ["win32", "windows", "sunos"])
def test_unsupported_host_is_reported_honestly(host: str) -> None:
    report = detect_capabilities(platform_name=host)
    for capability in Capability:
        assert report.status(capability) is CapabilityStatus.UNSUPPORTED_PLATFORM
    assert set(report.permissions) == {permission.value for permission in Permission}
    assert all(
        info.state is PermissionState.UNKNOWN for info in report.permissions.values()
    )


def test_unsupported_report_serializes_like_a_real_one() -> None:
    payload = unavailable_report("sunos").as_dict()
    assert payload["platform"] == "sunos"
    assert set(payload["capabilities"]) == {capability.value for capability in Capability}
    assert set(payload["permissions"]) == {permission.value for permission in Permission}


def test_report_rejects_an_unknown_capability_name() -> None:
    report = CapabilityReport(platform="linux")
    with pytest.raises(ValueError):

        report.set(CapabilityInfo("made_up", CapabilityStatus.AVAILABLE))


def test_capability_report_serializes_for_doctor() -> None:
    report = CapabilityReport(platform="linux")
    report.permissions["microphone"] = PermissionInfo(
        Permission.MICROPHONE.value, PermissionState.GRANTED, "ok"
    )
    payload = report.as_dict()
    assert payload["platform"] == "linux"
    assert payload["permissions"]["microphone"]["state"] == "granted"


def test_unavailable_accessibility_is_a_property_and_never_truthy() -> None:
    from keyless.platform.base import NotSupportedError
    from keyless.platform.stub import UnsupportedAccessibilityBridge

    bridge = UnsupportedAccessibilityBridge("macos")
    assert bridge.available is False
    assert not callable(bridge.available)
    with pytest.raises(NotSupportedError):
        bridge.scan_active_window()


@pytest.mark.parametrize(
    "module",
    [
        "keyless.platform.windows",
        "keyless.platform.windows.pointer",
        "keyless.platform.macos.accessibility",
        "keyless.platform.macos.hotkeys",
        "keyless.platform.macos.autostart",
        "keyless.platform.macos.stage_window",
        "keyless.platform.macos.capabilities",
        "keyless.platform.linux.autostart",
        "keyless.platform.linux.permissions",
    ],
)
def test_statically_unreachable_modules_stay_deleted(module: str) -> None:
    try:
        spec = importlib.util.find_spec(module)
    except ModuleNotFoundError:
        spec = None
    assert spec is None


def test_platform_factory_names_only_supported_hosts() -> None:
    from keyless.platform import router
    from keyless.platform.base import NotSupportedError

    assert router.SUPPORTED_HOSTS == ("linux", "macos")
    assert router.current_host("linux2") == "linux"
    assert router.current_host("darwin") == "macos"
    assert router.current_host("win32") == "windows"
    with pytest.raises(NotSupportedError, match="supported hosts: linux, macos"):
        router.get_display_layout("win32")
    with pytest.raises(NotSupportedError, match="pointer control"):
        router.create_pointer_backend(1920, 1080, platform_name="win32")


def test_detect_capabilities_injects_the_cua_probe_and_paths() -> None:
    class _Paths:
        def as_dict(self) -> dict[str, str]:
            return {"data": "/tmp/keyless"}

    report = detect_capabilities(
        platform_name="darwin",
        paths=_Paths(),
        cua_status=lambda: {"ready": True, "version": "9.9.9", "target": "test"},
    )
    assert report.paths == {"data": "/tmp/keyless"}
    cua = report.get(Capability.CUA_DRIVER)
    assert cua is not None and cua.status is CapabilityStatus.AVAILABLE
    assert "9.9.9" in cua.detail



_UPWARD_PREFIXES = (
    "keyless.gaze",
    "keyless.ipc",
    "keyless.models",
    "keyless.router",
    "keyless.routing",
    "keyless.browser",
    "keyless.web",
    "keyless.daemon",
    "keyless.main",
)

# Function-local model probes keep a documented seam until the app injects them.
_LAZY_UPWARD_ALLOWLIST = {
    ("probes.py", "_model_cua_status", "keyless.models"),
    ("router.py", "_cua_status", "keyless.models"),
}


def _module_level_imports(path: Path) -> list[tuple[int, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: list[tuple[int, str]] = []
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module:
            found.append((node.lineno, node.module))
        elif isinstance(node, ast.Import):
            found.extend((node.lineno, alias.name) for alias in node.names)
    return found


def _function_local_imports(path: Path) -> list[tuple[str, str]]:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found: list[tuple[str, str]] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for child in ast.walk(node):
            module = None
            if isinstance(child, ast.ImportFrom):
                module = child.module
            elif isinstance(child, ast.Import) and child.names:
                module = child.names[0].name
            if module:
                found.append((node.name, module))
    return found


def test_platform_has_no_module_level_upward_imports() -> None:
    violations = []
    for path in _owned_platform_files():
        for lineno, module in _module_level_imports(path):
            if module.startswith(_UPWARD_PREFIXES):
                violations.append(f"{path.relative_to(PLATFORM_ROOT)}:{lineno} imports {module}")
    assert violations == []


def test_platform_lazy_upward_imports_are_allowlisted() -> None:
    realised = set()
    for path in _owned_platform_files():
        for function, module in _function_local_imports(path):
            if module.startswith(_UPWARD_PREFIXES):
                realised.add((path.name, function, module))
    assert realised == _LAZY_UPWARD_ALLOWLIST
