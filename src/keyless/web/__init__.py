"""Unified local desktop app UI for Keyless (served by ControlServer)."""

from __future__ import annotations

import shutil
import subprocess
import sys
import webbrowser
from pathlib import Path

STATIC_DIR = Path(__file__).with_name("static")

_LINUX_APP_BROWSERS = (
    "google-chrome",
    "google-chrome-stable",
    "chromium",
    "chromium-browser",
    "brave-browser",
    "microsoft-edge",
    "vivaldi",
)

_MACOS_APP_BROWSERS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
)


def _open_standalone_app_window(url: str) -> bool:
    """Launch Keyless in a chromeless standalone desktop window (--app) when available."""
    if sys.platform.startswith("linux"):
        for binary in _LINUX_APP_BROWSERS:
            exe = shutil.which(binary)
            if not exe:
                continue
            try:
                subprocess.Popen(
                    [exe, f"--app={url}", "--window-size=1080,740", "--class=Keyless"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return True
            except OSError:
                continue
    elif sys.platform == "darwin":
        for exe in _MACOS_APP_BROWSERS:
            if not Path(exe).is_file():
                continue
            try:
                subprocess.Popen(
                    [exe, f"--app={url}", "--window-size=1080,740"],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return True
            except OSError:
                continue
    return False


def open_browser_url(url: str) -> bool:
    """Open Keyless in a standalone desktop app window, falling back to the default browser."""
    if _open_standalone_app_window(url):
        return True
    if sys.platform.startswith("linux"):
        xdg = shutil.which("xdg-open")
        if xdg:
            try:
                subprocess.Popen(
                    [xdg, url],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return True
            except OSError:
                pass
    elif sys.platform == "darwin":
        opener = shutil.which("open")
        if opener:
            try:
                subprocess.Popen(
                    [opener, url],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                )
                return True
            except OSError:
                pass
    try:
        return bool(webbrowser.open(url, new=2))
    except Exception:
        return False


__all__ = ["STATIC_DIR", "open_browser_url"]
