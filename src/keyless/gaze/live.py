"""Live perception wiring for session recording.

Screen/active-window capture, the candidate generator built from whatever
perception sources exist on this host, and the non-grabbing Linux click
observer.  Every platform import is lazy, so importing the flywheel needs no
display server, camera or input device.

Honesty rules (AGENTS.md): unsupported perception degrades to an unavailable
source instead of crashing, and no code here moves the real pointer.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from keyless.gaze.candidate_generator import CandidateGenerator

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ScreenSnapshot:
    """One captured screen context for candidate generation and logging."""

    display_id: int = 0
    app: str = "unknown"
    window_id: int | None = None
    image_bgr: Any = None
    png_bytes: bytes | None = None
    screenshot_hash: str | None = None


def build_live_generator(
    *,
    ax_bridge: Any | None = None,
    dom_bridge: Any | None = None,
    use_ocr: bool = True,
    use_visual: bool = False,
) -> CandidateGenerator:
    """Build a CandidateGenerator from whatever perception sources exist on this host."""
    if ax_bridge is None:
        from keyless.platform.router import current_host

        host = current_host()
        if host == "linux":
            try:
                from keyless.platform.linux.accessibility import (
                    LinuxDesktopAccessibilityBridge,
                )

                ax_bridge = LinuxDesktopAccessibilityBridge()
            except Exception:
                ax_bridge = None
        elif host == "macos":
            try:
                from keyless.platform.macos.accessibility import (
                    MacOSDesktopAccessibilityBridge,
                )

                ax_bridge = MacOSDesktopAccessibilityBridge()
            except Exception:
                ax_bridge = None
        else:
            from keyless.platform.stub import UnsupportedAccessibilityBridge

            ax_bridge = UnsupportedAccessibilityBridge(host)

    ocr_fn = None
    if use_ocr:
        try:
            from rapidocr_onnxruntime import RapidOCR

            engine = RapidOCR()

            def _ocr(image: Any):
                result, _elapsed = engine(image)
                items = []
                for box, text, score in result or []:
                    xs = [pt[0] for pt in box]
                    ys = [pt[1] for pt in box]
                    x1, y1 = int(min(xs)), int(min(ys))
                    items.append(
                        ((x1, y1, int(max(xs)) - x1, int(max(ys)) - y1), text, float(score))
                    )
                return items

            ocr_fn = _ocr
        except Exception:
            ocr_fn = None

    visual_fn = None
    if use_visual:
        try:
            from keyless.vision.ui_detector import GazeUIDetector

            detector = GazeUIDetector()

            def _visual(image: Any):
                return detector._detect_visual_ui_contours(image, 0, 0, [])

            visual_fn = _visual
        except Exception:
            visual_fn = None

    return CandidateGenerator(
        ax_bridge=ax_bridge,
        dom_bridge=dom_bridge,
        ocr_fn=ocr_fn,
        visual_fn=visual_fn,
    )


def _linux_desktop_env() -> dict[str, str]:
    """Populate WAYLAND_DISPLAY / DISPLAY / XAUTHORITY from /run/user/<uid> if unset."""
    env = dict(os.environ)
    uid = os.getuid() if hasattr(os, "getuid") else 1000
    runtime_dir = Path(env.get("XDG_RUNTIME_DIR") or f"/run/user/{uid}")
    if not env.get("WAYLAND_DISPLAY"):
        sockets = [
            s for s in sorted(runtime_dir.glob("wayland-[0-9]*")) if not s.name.endswith(".lock")
        ]
        if sockets:
            env["WAYLAND_DISPLAY"] = sockets[0].name
    if not env.get("DISPLAY"):
        x11_sockets = sorted(Path("/tmp/.X11-unix").glob("X[0-9]*"))
        if x11_sockets:
            num = x11_sockets[0].name.lstrip("X")
            env["DISPLAY"] = f":{num}"
    if not env.get("XAUTHORITY"):
        xauths = sorted(runtime_dir.glob("xauth_*"), key=lambda p: p.stat().st_mtime, reverse=True)
        if xauths:
            env["XAUTHORITY"] = str(xauths[0])
    return env


def _kde_kwin_cursor_xy(env: dict[str, str]) -> tuple[float, float] | None:
    """Query global cursor position on KDE Plasma Wayland via a transient KWin script."""
    qdbus = shutil.which("qdbus6") or shutil.which("qdbus")
    if qdbus is None:
        return None
    marker = f"KEYLESS_CURSOR_{time.monotonic_ns()}:"
    js = f'print("{marker}" + workspace.cursorPos.x + "," + workspace.cursorPos.y);\n'
    fd, script_path = tempfile.mkstemp(prefix="kk_cursor_", suffix=".js")
    os.close(fd)
    plugin_name = f"kk_cursor_{os.getpid()}"
    try:
        Path(script_path).write_text(js, encoding="utf-8")
        load_res = subprocess.run(
            [
                qdbus,
                "org.kde.KWin",
                "/Scripting",
                "org.kde.kwin.Scripting.loadScript",
                script_path,
                plugin_name,
            ],
            env=env,
            capture_output=True,
            text=True,
            timeout=0.6,
            check=False,
        )
        sid = load_res.stdout.strip()
        if load_res.returncode != 0 or not sid.isdigit():
            return None
        subprocess.run(
            [qdbus, "org.kde.KWin", f"/Scripting/Script{sid}", "org.kde.kwin.Script.run"],
            env=env,
            capture_output=True,
            timeout=0.6,
            check=False,
        )
        subprocess.run(
            [qdbus, "org.kde.KWin", "/Scripting", "org.kde.kwin.Scripting.unloadScript", plugin_name],
            env=env,
            capture_output=True,
            timeout=0.6,
            check=False,
        )
        journal = subprocess.run(
            ["journalctl", "--user", "-u", "plasma-kwin_wayland.service", "-n", "12", "--no-pager"],
            env=env,
            capture_output=True,
            text=True,
            timeout=0.6,
            check=False,
        )
        for line in reversed(journal.stdout.splitlines()):
            if marker in line:
                coords = line.split(marker, 1)[1].strip()
                if "," in coords:
                    xs, ys = coords.split(",", 1)
                    return float(xs.strip()), float(ys.strip())
    except Exception:
        return None
    finally:
        try:
            Path(script_path).unlink(missing_ok=True)
        except OSError:
            pass
    return None


def build_live_screen_provider(*, capture_pixels: bool = False) -> Callable[[], ScreenSnapshot | None]:
    """Return a best-effort screen/active-window provider for the current host."""
    from keyless.platform.router import current_host, get_display_layout

    host = current_host()
    if host == "linux":
        try:
            from keyless.platform.linux.accessibility import LinuxDesktopAccessibilityBridge
            from keyless.platform.linux.screen import WaylandScreenCapturer

            capturer = WaylandScreenCapturer()
            ax_bridge = LinuxDesktopAccessibilityBridge()
            layout = get_display_layout()

            def _linux_snap() -> ScreenSnapshot:
                ctx = None
                try:
                    ctx = capturer.get_active_window_context(
                        layout.total_width,
                        layout.total_height,
                        desktop_atspi=ax_bridge,
                    )
                except Exception:
                    ctx = None
                img = None
                if capture_pixels:
                    try:
                        img = capturer.capture_full_desktop()
                    except Exception:
                        img = None
                app = ctx.app_id if ctx and ctx.app_id else "unknown"
                win_id = abs(hash((app, ctx.title))) % (2**31) if ctx else None
                return ScreenSnapshot(display_id=0, app=app, window_id=win_id, image_bgr=img)

            return _linux_snap
        except Exception:
            pass
    elif host == "macos":
        try:
            from keyless.platform.macos.screen import macOSScreenSource

            src = macOSScreenSource()

            def _macos_snap() -> ScreenSnapshot:
                img = None
                if capture_pixels:
                    try:
                        img = src.capture_full_desktop()
                    except Exception:
                        img = None
                return ScreenSnapshot(display_id=0, app="unknown", window_id=None, image_bgr=img)

            return _macos_snap
        except Exception:
            pass

    return lambda: ScreenSnapshot(display_id=0, app="unknown", window_id=None)


def _best_effort_cursor_xy() -> tuple[float, float] | None:
    """Read OS pointer position without moving it; None when unavailable."""
    from keyless.platform.router import current_host, pointer_position

    pos = pointer_position()
    if pos is not None:
        return pos
    if current_host() == "linux":
        env = _linux_desktop_env()
        # 1. Hyprland Wayland
        try:
            proc = subprocess.run(
                ["hyprctl", "cursorpos"],
                env=env,
                capture_output=True,
                text=True,
                timeout=0.4,
                check=False,
            )
            if proc.returncode == 0 and "," in proc.stdout:
                parts = [p.strip() for p in proc.stdout.strip().split(",", 1)]
                return float(parts[0]), float(parts[1])
        except Exception:
            pass
        # 2. KDE Plasma Wayland (KWin scripting)
        kwin_pos = _kde_kwin_cursor_xy(env)
        if kwin_pos is not None:
            return kwin_pos
        # 3. X11 / XWayland fallback
        try:
            proc = subprocess.run(
                ["xdotool", "getmouselocation", "--shell"],
                env=env,
                capture_output=True,
                text=True,
                timeout=0.4,
                check=False,
            )
            if proc.returncode == 0:
                vals: dict[str, float] = {}
                for line in proc.stdout.splitlines():
                    if "=" in line:
                        k, v = line.split("=", 1)
                        if k in ("X", "Y"):
                            try:
                                vals[k] = float(v)
                            except ValueError:
                                pass
                if "X" in vals and "Y" in vals:
                    return vals["X"], vals["Y"]
        except Exception:
            pass
    return None


class LinuxClickObserver:
    """Non-grabbing evdev left-click listener for live session recording.

    Degrades honestly when ``evdev`` is missing or ``/dev/input/event*`` lacks
    read permissions.  Never injects or moves the pointer.
    """

    def __init__(
        self,
        on_click: Callable[[float, float], None],
        *,
        position_fn: Callable[[], tuple[float, float] | None] | None = None,
    ) -> None:
        self._on_click = on_click
        self._position_fn = position_fn or _best_effort_cursor_xy
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._devices: list[Any] = []
        self.unavailable_reason: str = ""

    def _discover_devices(self) -> list[Any]:
        try:
            import evdev
            from evdev import ecodes
        except ImportError:
            self.unavailable_reason = "evdev package not installed"
            return []

        found: list[Any] = []
        for path in evdev.list_devices():
            try:
                dev = evdev.InputDevice(path)
                caps = dev.capabilities()
                keys = caps.get(ecodes.EV_KEY, [])
                if ecodes.BTN_LEFT in keys:
                    found.append(dev)
                else:
                    dev.close()
            except Exception:
                continue
        if not found:
            self.unavailable_reason = (
                "no readable /dev/input/event* pointer devices (check input group permissions)"
            )
        return found

    def start(self) -> bool:
        self._devices = self._discover_devices()
        if not self._devices:
            return False
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._loop, name="gaze-click-observer", daemon=True
        )
        self._thread.start()
        return True

    def _loop(self) -> None:
        import select
        from evdev import ecodes

        while not self._stop.is_set():
            try:
                rlist, _, _ = select.select(self._devices, [], [], 0.2)
            except Exception:
                break
            for dev in rlist:
                try:
                    for ev in dev.read():
                        if ev.type == ecodes.EV_KEY and ev.code == ecodes.BTN_LEFT and ev.value == 1:
                            pos = self._position_fn()
                            if pos is not None:
                                try:
                                    self._on_click(pos[0], pos[1])
                                except Exception:
                                    logger.debug("click observer callback failed", exc_info=True)
                except BlockingIOError:
                    continue
                except Exception:
                    continue

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.0)
        for dev in self._devices:
            try:
                dev.close()
            except Exception:
                pass
        self._devices = []


__all__ = [
    "LinuxClickObserver",
    "ScreenSnapshot",
    "build_live_generator",
    "build_live_screen_provider",
]
