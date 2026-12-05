"""Visible persistent Playwright session with ref-tagged DOM observations and gaze scrolling."""

from __future__ import annotations

import asyncio
import logging
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from playwright.async_api import BrowserContext, Page, Playwright, async_playwright

from keyless.browser import page_tools
from keyless.browser.extension import (
    cdp_load_unpacked_extension,
    chrome_extension_dir,
    eval_firefox_chrome_js,
    firefox_extension_dir,
    install_firefox_temp_addon,
    pick_free_localhost_port,
    prefer_system_chrome,
)
from keyless.browser.page_scripts import INIT_JS, SNAPSHOT_JS, split_view_js
from keyless.browser.profile_sync import (
    default_playwright_firefox_profile,
    sync_firefox_profile,
)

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


@dataclass
class PageObservation:
    """Structured snapshot of the currently visible browser tab."""

    url: str
    title: str
    tabs: list[str]
    manifest: str
    text_excerpt: str


class PlaywrightFirefoxSession:
    """Persistent, visible Playwright Firefox instance backed by cloned local Firefox stores."""

    def __init__(
        self,
        profile_dir: Path | None = None,
        auto_seed_on_first_run: bool = True,
        headless: bool = False,
        extension_dir: Path | None = None,
        install_extension: bool = True,
    ) -> None:
        self.profile_dir = (
            profile_dir if profile_dir is not None else default_playwright_firefox_profile()
        )
        self.auto_seed_on_first_run = auto_seed_on_first_run
        self.headless = headless
        self.extension_dir = extension_dir
        self.install_extension = install_extension
        self._pw: Playwright | None = None
        self._context: BrowserContext | None = None
        self._last_page: Page | None = None
        self._installed_addon_id: str | None = None
        self._rdp_port: int | None = None
        self._cdp_ws: Any = None
        self.active_window_title: str = ""
        self.active_tab_url: str = ""
        self.active_tab_title: str = ""

    @property
    def is_running(self) -> bool:
        return self._context is not None

    async def start(self) -> None:
        if self._context is not None:
            return

        # Seed once from the user's normal Firefox profile if this directory has no cookies yet
        if self.auto_seed_on_first_run and not (self.profile_dir / "cookies.sqlite").exists():
            try:
                _, copied = sync_firefox_profile(dst_profile=self.profile_dir)
                logger.info(
                    "Seeded Playwright Firefox profile (%s) with: %s",
                    self.profile_dir,
                    ", ".join(copied),
                )
            except FileNotFoundError as exc:
                logger.info("Starting fresh Playwright Firefox profile (%s)", exc)
                self.profile_dir.mkdir(parents=True, exist_ok=True)
        else:
            self.profile_dir.mkdir(parents=True, exist_ok=True)

        self._pw = await async_playwright().start()
        if prefer_system_chrome():
            await self._start_chrome()
        else:
            await self._start_firefox()

        assert self._context is not None
        await self._context.add_init_script(INIT_JS)
        self._context.on("page", self._on_new_page)
        self._context.on("close", self._on_context_close)
        self._last_page = (
            self._context.pages[-1] if self._context.pages else await self._context.new_page()
        )

    async def _start_chrome(self) -> None:
        assert self._pw is not None
        chrome_profile = self.profile_dir.parent / "playwright-chrome-profile"
        chrome_profile.mkdir(parents=True, exist_ok=True)
        cdp_port = pick_free_localhost_port()
        self._context = await self._pw.chromium.launch_persistent_context(
            user_data_dir=str(chrome_profile.resolve()),
            channel="chrome",
            headless=self.headless,
            no_viewport=True,
            ignore_default_args=["--disable-extensions"],
            args=[
                f"--remote-debugging-port={cdp_port}",
                "--enable-unsafe-extension-debugging",
                "--no-default-browser-check",
            ],
        )
        ext_dir = chrome_extension_dir() if self.install_extension else None
        if ext_dir is None:
            return
        try:
            ext_id, self._cdp_ws = await cdp_load_unpacked_extension(cdp_port, ext_dir)
        except Exception as exc:
            logger.warning("Chrome extension auto-install failed: %s", exc)
            return
        if ext_id:
            self._installed_addon_id = ext_id
            logger.info("Installed Keyless Chrome extension %s from %s", ext_id, ext_dir)
            print(f"[Browser] Auto-installed Chrome extension: {ext_id}")

    async def _start_firefox(self) -> None:
        assert self._pw is not None
        env = dict(os.environ)
        env.setdefault("MOZ_ENABLE_WAYLAND", "1")
        self._rdp_port = pick_free_localhost_port()
        self._context = await self._pw.firefox.launch_persistent_context(
            user_data_dir=str(self.profile_dir.resolve()),
            headless=self.headless,
            no_viewport=True,  # Normal resizable window; never locked to 1280x720
            env=env,
            args=["--start-debugger-server", str(self._rdp_port)],
            firefox_user_prefs=_FIREFOX_PREFS,
        )
        ext_dir = firefox_extension_dir(self.extension_dir) if self.install_extension else None
        if ext_dir is None or self._rdp_port is None:
            return
        self._installed_addon_id = await asyncio.to_thread(
            install_firefox_temp_addon, self._rdp_port, ext_dir
        )
        if self._installed_addon_id:
            logger.info(
                "Installed Keyless Firefox extension %s from %s",
                self._installed_addon_id,
                ext_dir,
            )
            print(f"[Browser] Auto-installed Firefox extension: {self._installed_addon_id}")

    def _on_new_page(self, page: Page) -> None:
        self._last_page = page

    def _on_context_close(self, _ctx: BrowserContext) -> None:
        self._context = None
        self._last_page = None

    async def stop(self) -> None:
        if self._cdp_ws is not None:
            try:
                await self._cdp_ws.close()
            except Exception:
                pass
            self._cdp_ws = None
        if self._context is not None:
            try:
                await self._context.close()
            except Exception:
                pass
        if self._pw is not None:
            try:
                await self._pw.stop()
            except Exception:
                pass
        self._context = None
        self._pw = None
        self._last_page = None
        self._rdp_port = None

    async def _new_page_after_relaunch(self) -> Page:
        # Firefox destroys its browser window when the last tab closes, leaving a zombie
        # BrowserContext ("delayedStartupPromise, window is null"). Cleanly relaunch it.
        await self.stop()
        await self.start()
        assert self._context is not None
        pages = [p for p in self._context.pages if not p.is_closed()]
        return pages[-1] if pages else await self._context.new_page()

    async def get_active_page(self) -> Page:
        await self.start()
        assert self._context is not None
        pages = [p for p in self._context.pages if not p.is_closed()]
        if not pages:
            try:
                self._last_page = await self._context.new_page()
                return self._last_page
            except Exception as exc:
                logger.info("Playwright browser window closed (%s); relaunching.", exc)
                self._last_page = await self._new_page_after_relaunch()
                return self._last_page

        # 0. Ground-truth active tab from the WebExtension (Split-View & multi-window exact)
        target_url = (self.active_tab_url or "").strip()
        target_title = (self.active_tab_title or "").strip().lower()
        if target_url:
            exact = [p for p in pages if (p.url or "").strip() == target_url]
            if exact:
                self._last_page = exact[-1]
                return exact[-1]
            norm_target = target_url.rstrip("/")
            near = [p for p in pages if (p.url or "").strip().rstrip("/") == norm_target]
            if near:
                self._last_page = near[-1]
                return near[-1]

        visible_entries = await self._visible_pages(pages)
        if visible_entries:
            if target_title:
                ext_title_matches = [
                    e for e in visible_entries if e[3] and e[3].strip().lower() == target_title
                ]
                if ext_title_matches:
                    self._last_page = ext_title_matches[-1][0]
                    return ext_title_matches[-1][0]

            # 1. Exact focused tab (handles Split View & side-by-side windows)
            focused_entries = [e for e in visible_entries if e[1]]
            if focused_entries:
                best = max(focused_entries, key=lambda e: e[2])
                self._last_page = best[0]
                return best[0]

            # 2. Active OS window title match (e.g. when focus is in the address bar/chrome)
            win_low = (self.active_window_title or "").strip().lower()
            if win_low:
                title_matches = [
                    e for e in visible_entries if e[3] and e[3].strip().lower() in win_low
                ]
                if title_matches:
                    best = max(title_matches, key=lambda e: (len(e[3]), e[2]))
                    self._last_page = best[0]
                    return best[0]

            most_recent = max(visible_entries, key=lambda e: e[2])
            if most_recent[2] > 0:
                self._last_page = most_recent[0]
                return most_recent[0]

            if self._last_page is not None and any(e[0] is self._last_page for e in visible_entries):
                return self._last_page

            self._last_page = visible_entries[-1][0]
            return self._last_page

        if self._last_page is not None and not self._last_page.is_closed():
            return self._last_page
        self._last_page = pages[-1]
        return self._last_page

    @staticmethod
    async def _visible_pages(pages: list[Page]) -> list[tuple[Page, bool, float, str]]:
        # Inspect every open page so Split View & multi-window pick ONLY the truly focused tab
        # instead of whichever visible tab happens to appear last in context.pages.
        visible: list[tuple[Page, bool, float, str]] = []
        for p in pages:
            try:
                info = await p.evaluate(
                    """() => ({
                        vis: document.visibilityState === 'visible',
                        focused: document.hasFocus(),
                        lastFocus: Number(window.__kkLastFocusAt || 0),
                        title: String(document.title || '')
                    })"""
                )
            except Exception:
                continue
            if info.get("vis"):
                visible.append(
                    (
                        p,
                        bool(info.get("focused")),
                        float(info.get("lastFocus") or 0.0),
                        str(info.get("title") or ""),
                    )
                )
        return visible

    async def observe(self, max_items: int = 90) -> PageObservation:
        p = await self.get_active_page()
        data: dict[str, Any] = await p.evaluate(SNAPSHOT_JS, max_items)
        pages = [pg for pg in self._context.pages if not pg.is_closed()] if self._context else [p]
        tabs = [f"{i}: {(await pg.title()) or pg.url}" for i, pg in enumerate(pages)]

        lines = [
            f"URL: {data['url']}",
            f"Title: {data['title']}",
            f"Scroll: {data['scroll_y']}/{data['max_scroll']}px",
            "Tabs: " + " | ".join(tabs),
            "Interactive Elements:",
        ]
        for it in data["items"]:
            marker = "" if it["in_view"] else " (offscreen)"
            state = f" ({it['state']})" if it.get("state") else ""
            choices = f" options: {it['choices']}" if it.get("choices") else ""
            lines.append(
                f"  [{it['ref']}] {it['role']} \"{it['label']}\"{state}{choices}{marker}"
            )

        return PageObservation(
            url=data["url"],
            title=data["title"],
            tabs=tabs,
            manifest="\n".join(lines),
            text_excerpt=data["text_excerpt"],
        )

    async def navigate(self, url: str) -> str:
        p = await self.get_active_page()
        await p.goto(page_tools.normalize_url(url), wait_until="domcontentloaded", timeout=15000)
        await p.wait_for_timeout(400)
        return f"Navigated to {p.url}"

    async def click_ref(self, ref: str, fallback_text: str = "") -> str:
        return await page_tools.click_ref(await self.get_active_page(), ref, fallback_text)

    async def type_ref(self, ref: str, text: str, press_enter: bool = False) -> str:
        return await page_tools.type_ref(await self.get_active_page(), ref, text, press_enter)

    async def select_option(self, ref: str, option: str) -> str:
        return await page_tools.select_option(await self.get_active_page(), ref, option)

    async def set_checked(self, ref: str, checked: bool = True) -> str:
        return await page_tools.set_checked(await self.get_active_page(), ref, checked)

    async def press_key(self, key: str) -> str:
        return await page_tools.press_key(await self.get_active_page(), key)

    async def scroll_at_gaze(
        self,
        gaze_x: float,
        gaze_y: float,
        direction: str = "down",
        amount_px: int = 520,
        continuous: str = "",
        win_origin: tuple[int, int] | None = None,
    ) -> dict[str, Any]:
        return await page_tools.scroll_at_gaze(
            await self.get_active_page(),
            gaze_x,
            gaze_y,
            direction=direction,
            amount_px=amount_px,
            continuous=continuous,
            win_origin=win_origin,
        )

    async def scroll(self, direction: str = "down", amount: int = 600) -> str:
        return await page_tools.scroll(await self.get_active_page(), direction, amount)

    async def go_back(self) -> str:
        return await page_tools.go_back(await self.get_active_page())

    async def new_tab(self, url: str = "") -> str:
        await self.start()
        assert self._context is not None
        try:
            page = await self._context.new_page()
        except Exception as exc:
            logger.info("new_tab hit closed browser window (%s); relaunching.", exc)
            page = await self._new_page_after_relaunch()
        self._last_page = page
        if url:
            await page.goto(
                page_tools.normalize_url(url), wait_until="domcontentloaded", timeout=15000
            )
        return f"Opened new tab {page.url}"

    async def close_tab(self) -> str:
        p = await self.get_active_page()
        remaining = [
            pg for pg in (self._context.pages if self._context else []) if not pg.is_closed()
        ]
        await p.close()
        if len(remaining) <= 1:
            # Closing the last tab destroys the XUL window; reset so the next command relaunches.
            await self.stop()
        return "Closed current tab"

    async def switch_tab(self, index: int) -> str:
        await self.start()
        assert self._context is not None
        pages = [pg for pg in self._context.pages if not pg.is_closed()]
        if 0 <= index < len(pages):
            self._last_page = pages[index]
            await self._last_page.bring_to_front()
            return f"Switched to tab {index}: {self._last_page.url}"
        return f"Invalid tab index {index}"

    async def split_view(self, action: str = "add") -> bool:
        """Control native Firefox Split View ('add', 'separate', 'reverse', 'left', 'right', 'switch')."""
        await self.start()
        if self._rdp_port is None:
            return False
        act = (action or "add").strip().lower()
        js = split_view_js(act)
        try:
            res = await asyncio.to_thread(eval_firefox_chrome_js, self._rdp_port, js)
            return bool(res)
        except Exception as exc:
            logger.warning("split_view(%s) failed: %s", act, exc)
            return False

    async def screenshot_jpeg(self) -> bytes:
        return await page_tools.screenshot_jpeg(await self.get_active_page())
