"""The browser-wide types: one kind enum and the seam where browsers differ."""

from __future__ import annotations

import os
import shutil
from enum import Enum
from pathlib import Path
from typing import Protocol

from playwright.async_api import BrowserContext, Playwright

from keyless.config.paths import current_paths


class BrowserKind(Enum):
    """The two browsers Playwright can drive with the Keyless extension installed."""

    CHROMIUM = "chromium"
    FIREFOX = "firefox"


_PROFILE_DIRS: dict[BrowserKind, str] = {
    BrowserKind.CHROMIUM: "playwright-chrome-profile",
    BrowserKind.FIREFOX: "playwright-firefox",
}


def default_profile_dir(kind: BrowserKind) -> Path:
    """Where the persistent profile for `kind` lives inside the Keyless data dir."""
    return current_paths().data_dir / _PROFILE_DIRS[kind]


def detect_browser() -> BrowserKind:
    """Prefer installed Google Chrome unless KEYLESS_BROWSER picks a browser."""
    forced = os.environ.get("KEYLESS_BROWSER", "").strip().lower()
    if forced == "firefox":
        return BrowserKind.FIREFOX
    if forced in ("chrome", "chromium"):
        return BrowserKind.CHROMIUM
    has_chrome = Path("/Applications/Google Chrome.app").exists() or any(
        shutil.which(name) for name in ("google-chrome", "google-chrome-stable")
    )
    return BrowserKind.CHROMIUM if has_chrome else BrowserKind.FIREFOX


class BrowserTarget(Protocol):
    """Everything browser-specific: launching, installing the extension, privileged JS.

    `PlaywrightSession` owns all page behaviour and drives this seam; the two
    adapters in `targets` are the only code that may branch on `BrowserKind`.
    """

    kind: BrowserKind

    async def launch(
        self,
        playwright: Playwright,
        *,
        profile_dir: Path,
        headless: bool,
        extension_dir: Path | None,
    ) -> BrowserContext: ...

    async def close(self) -> None: ...

    async def split_view(self, action: str) -> bool: ...
