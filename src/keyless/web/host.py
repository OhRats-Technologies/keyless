"""Host probes: devices, OS permissions, process restart, input-access fix."""

from __future__ import annotations

import os
import sys
import threading
from dataclasses import asdict
from typing import Any

from keyless.config.schema import AppConfig

_LINUX_INPUT_CMD = (
    'sudo usermod -aG input "$USER" && '
    'sudo setfacl -m "u:$USER:rw" /dev/input/event*'
)


def manual_input_command() -> str:
    """Shell fix for locked input devices; only Linux has one (macOS uses System Settings)."""
    from keyless.platform.router import current_host

    return _LINUX_INPUT_CMD if current_host() == "linux" else ""


class HostMixin:
    manual_input_command = staticmethod(manual_input_command)

    def audio_input_devices(self) -> dict[str, Any]:
        """Microphone inputs enumerated from the host runtime (PortAudio).

        Never raises: enumeration failures return an empty list plus an error
        string so the picker can show an explicit error state.
        """
        devices: list[dict[str, Any]] = []
        error = ""
        default_index: int | None = None
        try:
            import sounddevice as sd

            raw_default = sd.default.device
            if isinstance(raw_default, (list, tuple)) and raw_default:
                candidate = raw_default[0]
                if isinstance(candidate, int) and candidate >= 0:
                    default_index = candidate
            for index, device in enumerate(sd.query_devices()):
                channels = int(device.get("max_input_channels", 0))
                if channels > 0:
                    devices.append(
                        {
                            "id": index,
                            "name": str(device.get("name", "")),
                            "channels": channels,
                            "default": index == default_index,
                        }
                    )
        except Exception as exc:
            error = f"Audio device enumeration failed: {exc}"
        cfg = AppConfig.load(self.paths.settings_path)
        return {
            "devices": devices,
            "selected": cfg.audio_device,
            "default_index": default_index,
            "error": error,
        }

    def camera_devices(self) -> dict[str, Any]:
        """Cameras enumerated from the host platform layer (stable by-id paths).

        Never raises: enumeration failures return an empty list plus an error
        string so the picker can show an explicit error state.
        """
        devices: list[dict[str, Any]] = []
        error = ""
        try:
            from keyless.platform.router import list_cameras

            for cam in list_cameras():
                # macOS indexes shift when cameras come and go; store the AVFoundation uniqueID.
                stable = cam.id if cam.capabilities.get("unique_id") else cam.path
                devices.append({"id": str(stable), "name": str(cam.name)})
        except Exception as exc:
            error = f"Camera enumeration failed: {exc}"
        cfg = AppConfig.load(self.paths.settings_path)
        return {
            "devices": devices,
            "selected": {"cam1_by_id": cfg.cam1_by_id, "cam2_by_id": cfg.cam2_by_id},
            "camera_mode": cfg.camera_mode,
            "error": error,
        }

    def permission_setup(self) -> dict[str, Any]:
        """OS grants eye tracking needs, for the onboarding permission screens."""
        from keyless.platform.router import current_host

        host = current_host()
        if host != "macos":
            return {"host": host, "steps": []}
        from keyless.platform.macos.permissions import eye_setup_status

        steps = eye_setup_status()
        with self._lock:
            pub = self._publisher
        granted = {s["id"] for s in steps if s["state"] == "granted"}
        if pub is not None and "input_monitoring" in granted:
            pub.start_click_capture()  # picks up a grant made in System Settings
        return {"host": host, "steps": steps}

    def restart_process(self, *, on_before_exit: Any = None) -> None:
        """Quit and reopen this daemon so macOS grants (Screen Recording/Accessibility) take effect."""

        def _relaunch() -> None:
            if callable(on_before_exit):
                try:
                    on_before_exit()
                except Exception:
                    pass
            if sys.platform == "darwin":
                import subprocess
                from keyless.platform.macos.app_bundle import BUNDLE, RUN_SCRIPT

                if BUNDLE.is_dir() and RUN_SCRIPT.is_file():
                    subprocess.Popen(
                        [
                            "/bin/sh",
                            "-c",
                            'sleep 0.6; /usr/bin/open -n -g "$1"',
                            "_",
                            str(BUNDLE),
                        ],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                    )
                    os._exit(0)
            os.execv(sys.executable, [sys.executable, *sys.argv])

        threading.Timer(0.35, _relaunch).start()

    def request_setup_permission(self, step: str) -> dict[str, Any]:
        from keyless.platform.router import current_host

        if current_host() != "macos":
            raise ValueError("permission setup steps exist only on macOS")
        from keyless.platform.macos.permissions import request_eye_permission

        outcome = request_eye_permission(step)
        with self._lock:
            pub = self._publisher
        if step == "input_monitoring" and pub is not None:
            pub.start_click_capture()
        return {"step": step, "outcome": outcome, **self.permission_setup()}

    def grant_input_permission(self) -> dict[str, Any]:
        from keyless.gaze.curate import grant_linux_input_access, probe_lab_environment
        from keyless.platform.router import current_host

        if current_host() == "macos":
            # Same flow Hex uses: OS prompt first, else open the exact Privacy pane.
            res = self.request_setup_permission("input_monitoring")
            outcome = res["outcome"]
            messages = {
                "granted": "Input Monitoring is already allowed.",
                "prompted": "Allow Keyless in the macOS prompt, then try again.",
                "opened_settings": (
                    "System Settings is open on Input Monitoring. Switch Keyless on "
                    "(add it with + if it is missing), then try again."
                ),
            }
            return {
                "ok": outcome == "granted",
                "message": messages.get(outcome, outcome),
                "manual_command": "",
                "environment": asdict(probe_lab_environment()),
            }
        ok, message = grant_linux_input_access()
        return {
            "ok": ok,
            "message": message,
            "manual_command": manual_input_command(),
            "environment": asdict(probe_lab_environment()),
        }
