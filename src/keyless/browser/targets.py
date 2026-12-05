"""The two browser adapters behind `BrowserTarget`."""

from __future__ import annotations

import asyncio
import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from playwright.async_api import BrowserContext, Playwright

from keyless.browser.extension import (
    cdp_load_unpacked_extension,
    eval_privileged_js,
    install_firefox_temp_addon,
    pick_free_localhost_port,
)
from keyless.browser.profile_sync import sync_firefox_profile
from keyless.browser.target import BrowserKind, BrowserTarget

logger = logging.getLogger(__name__)

_FIREFOX_PREFS: dict[str, Any] = {
    "browser.startup.page": 3,
    "browser.sessionstore.resume_from_crash": True,
    "media.autoplay.default": 0,
    "media.hardware-video-decoding.enabled": True,
    "gfx.webrender.all": True,
    "browser.shell.checkDefaultBrowser": False,
    "browser.aboutwelcome.enabled": False,
    "devtools.debugger.remote-enabled": True,
    "devtools.debugger.prompt-connection": False,
    "devtools.chrome.enabled": True,
    "xpinstall.signatures.required": False,
}

_SPLIT_VIEW_JS = """(() => {
  const win = Services.wm.getMostRecentBrowserWindow();
  if (!win || !win.gBrowser) return false;
  const gb = win.gBrowser;
  const act = {action};
  if (act === "add") {
    const cmd = win.document.getElementById("Browser:AddTabSplitView");
    if (!cmd) return false;
    cmd.doCommand();
    return Boolean(gb.activeSplitView);
  }
  if (act === "separate") {
    const cmd = win.document.getElementById("Browser:SeparateTabSplitView")
      || win.document.getElementById("splitViewCmd_separateTabs");
    if (!cmd) return false;
    cmd.doCommand();
    return true;
  }
  if (act === "reverse") {
    const cmd = win.document.getElementById("splitViewCmd_reverseTabs");
    if (!cmd) return false;
    cmd.doCommand();
    return true;
  }
  const sv = gb.activeSplitView;
  if (!sv || !sv.tabs || sv.tabs.length < 2) return false;
  let targetTab = null;
  if (act === "left") targetTab = sv.tabs[0];
  else if (act === "right") targetTab = sv.tabs[1];
  else if (act === "switch") {
    const idx = sv.tabs.indexOf(gb.selectedTab);
    targetTab = sv.tabs[idx === 0 ? 1 : 0];
  }
  if (!targetTab) return false;
  gb.selectedTab = targetTab;
  if (gb.selectedBrowser) gb.selectedBrowser.focus();
  return true;
})()"""


@dataclass
class ChromiumTarget:
    """Launches Chrome and installs the unpacked extension over CDP."""

    kind = BrowserKind.CHROMIUM
    _extension_socket: Any = field(default=None, init=False)

    async def launch(
        self,
        playwright: Playwright,
        *,
        profile_dir: Path,
        headless: bool,
        extension_dir: Path | None,
    ) -> BrowserContext:
        profile_dir.mkdir(parents=True, exist_ok=True)
        cdp_port = pick_free_localhost_port()
        context = await playwright.chromium.launch_persistent_context(
            user_data_dir=str(profile_dir.resolve()),
            channel="chrome",
            headless=headless,
            no_viewport=True,
            ignore_default_args=["--disable-extensions"],
            args=[
                f"--remote-debugging-port={cdp_port}",
                "--enable-unsafe-extension-debugging",
                "--no-default-browser-check",
            ],
        )
        if extension_dir is None:
            return context
        try:
            ext_id, self._extension_socket = await cdp_load_unpacked_extension(
                cdp_port, extension_dir
            )
        except Exception as exc:
            logger.warning("Chrome extension auto-install failed: %s", exc)
            return context
        if ext_id:
            logger.info("Installed Keyless Chrome extension %s from %s", ext_id, extension_dir)
            print(f"[Browser] Auto-installed Chrome extension: {ext_id}")
        return context

    async def close(self) -> None:
        if self._extension_socket is not None:
            try:
                await self._extension_socket.close()
            except Exception:
                pass
            self._extension_socket = None

    async def split_view(self, action: str) -> bool:
        """Chrome has no native Firefox-style split view."""
        return False


@dataclass
class FirefoxTarget:
    """Launches Firefox and installs a temporary add-on over the RDP debugger."""

    autoseed_profile: bool = False
    kind = BrowserKind.FIREFOX
    _rdp_port: int | None = field(default=None, init=False)

    async def launch(
        self,
        playwright: Playwright,
        *,
        profile_dir: Path,
        headless: bool,
        extension_dir: Path | None,
    ) -> BrowserContext:
        self._seed_profile(profile_dir)
        env = dict(os.environ)
        env.setdefault("MOZ_ENABLE_WAYLAND", "1")
        rdp_port = pick_free_localhost_port()
        context = await playwright.firefox.launch_persistent_context(
            user_data_dir=str(profile_dir.resolve()),
            headless=headless,
            no_viewport=True,
            env=env,
            args=["--start-debugger-server", str(rdp_port)],
            firefox_user_prefs=_FIREFOX_PREFS,
        )
        self._rdp_port = rdp_port
        if extension_dir is None:
            return context
        addon_id = await asyncio.to_thread(install_firefox_temp_addon, rdp_port, extension_dir)
        if addon_id:
            logger.info("Installed Keyless Firefox extension %s from %s", addon_id, extension_dir)
            print(f"[Browser] Auto-installed Firefox extension: {addon_id}")
        return context

    def _seed_profile(self, profile_dir: Path) -> None:
        if self.autoseed_profile and not (profile_dir / "cookies.sqlite").exists():
            try:
                _, copied = sync_firefox_profile(dst_profile=profile_dir)
                logger.info(
                    "Seeded Playwright Firefox profile (%s) with: %s",
                    profile_dir,
                    ", ".join(copied),
                )
            except FileNotFoundError as exc:
                logger.info("Starting fresh Playwright Firefox profile (%s)", exc)
                profile_dir.mkdir(parents=True, exist_ok=True)
            return
        profile_dir.mkdir(parents=True, exist_ok=True)

    async def close(self) -> None:
        self._rdp_port = None

    async def split_view(self, action: str) -> bool:
        """Drive native Firefox Split View through its privileged chrome JS."""
        if self._rdp_port is None:
            return False
        act = (action or "add").strip().lower()
        js = _SPLIT_VIEW_JS.replace("{action}", json.dumps(act))
        try:
            result = await asyncio.to_thread(eval_privileged_js, self._rdp_port, js)
            return bool(result)
        except Exception as exc:
            logger.warning("split_view(%s) failed: %s", act, exc)
            return False


def build_target(kind: BrowserKind, *, autoseed_profile: bool = False) -> BrowserTarget:
    """Construct the one adapter responsible for `kind`."""
    if kind is BrowserKind.FIREFOX:
        return FirefoxTarget(autoseed_profile=autoseed_profile)
    return ChromiumTarget()
