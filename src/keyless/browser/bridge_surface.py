"""`BrowserSurface` over the Keyless DOM bridge: acts inside the user's own browser."""

from __future__ import annotations

import asyncio
import base64
from typing import Any

from keyless.browser.bridge import BrowserBridge
from keyless.browser.bridge_protocol import (
    BridgeCommand,
    CloseTab,
    ExecuteDomAction,
    History,
    Navigate,
    NewTab,
    PressKey,
    ScrollBy,
    ScrollDom,
    Screenshot,
    SelectOption,
    SetChecked,
    Snapshot,
    SwitchTabId,
    WaitFor,
)
from keyless.browser.surface import PageObservation

_SCROLL_STEP = {"up": -1, "down": 1}
_SLOW = {"navigate": 20.0, "history": 20.0, "screenshot": 4.0, "snapshot": 4.0}


def parse_ref(ref: str) -> int | None:
    """Accept 'e12', '[e12]', '12'; None when it names no element."""
    digits = (ref or "").strip().strip("[]").lstrip("eE")
    return int(digits) if digits.isdigit() else None


def _describe(action: str, data: dict[str, Any]) -> str:
    outcome = str(data.get("outcome", "failed"))
    effect = data.get("effect") or {}
    tail = f" (now at {effect['url']})" if isinstance(effect, dict) and effect.get("url") else ""
    detail = f": {data['detail']}" if data.get("detail") else ""
    return f"{action} -> {outcome}{tail}{detail}"


class BridgeSurface:
    """Every call is one bridge command; results are typed outcomes, never exceptions."""

    def __init__(
        self, bridge: BrowserBridge, native_click: object | None = None
    ) -> None:
        self.bridge = bridge
        self._native_click = native_click

    @property
    def is_running(self) -> bool:
        return self.bridge.is_connected

    async def start(self) -> None:
        return None

    async def stop(self) -> None:
        return None

    async def _call(self, command: BridgeCommand, timeout: float = 3.0) -> dict[str, Any]:
        return await asyncio.to_thread(self.bridge.request, command, timeout)

    async def observe(self, max_items: int = 120) -> PageObservation:
        snap = await self._call(Snapshot(max_items), _SLOW["snapshot"])
        tabs = await asyncio.to_thread(self.bridge.list_tabs)
        tab_lines = [f"{i}: {t.title or t.url}" + (" *" if t.active else "") for i, t in enumerate(tabs)]
        scroll = snap.get("scroll") or {}
        lines = [
            f"URL: {snap.get('url', '')}",
            f"Title: {snap.get('title', '')}",
            f"Scroll: {scroll.get('y', 0)}/{scroll.get('max', 0)}px",
            "Tabs: " + " | ".join(tab_lines),
        ]
        headings = snap.get("headings") or []
        if headings:
            lines.append("Headings: " + " | ".join(str(h.get("text", h) if isinstance(h, dict) else h) for h in headings[:12]))
        lines.append("Interactive Elements:")
        for it in snap.get("items", []):
            marker = "" if it.get("in_view") else " (offscreen)"
            state = ""
            if "checked" in it:
                state = " (checked)" if it["checked"] else " (unchecked)"
            elif it.get("value"):
                state = f" (value: {str(it['value'])[:40]})"
            lines.append(f"  [e{it['ref']}] {it.get('role') or it.get('tag')} \"{it.get('name', '')}\"{state}{marker}")
        return PageObservation(
            url=str(snap.get("url", "")),
            title=str(snap.get("title", "")),
            tabs=tab_lines,
            manifest="\n".join(lines),
            text_excerpt=str(snap.get("text_excerpt", "")),
        )

    async def navigate(self, url: str) -> str:
        return _describe("navigate", await self._call(Navigate(url), _SLOW["navigate"]))

    async def _by_ref(self, label: str, ref: str, make: Any, timeout: float = 3.0) -> str:
        n = parse_ref(ref)
        if n is None:
            return f"{label} -> not_found: no element ref given"
        return _describe(f"{label} e{n}", await self._call(make(n), timeout))

    async def click_ref(self, ref: str, fallback_text: str = "") -> str:
        return await self._by_ref("click", ref, lambda n: ExecuteDomAction(n, "click"))

    async def click_native(self, ref: str) -> str:
        """Locate the element and click it with the OS pointer (a trusted gesture)."""
        n = parse_ref(ref)
        if n is None or self._native_click is None:
            return await self.click_ref(ref)
        data = await self._call(ExecuteDomAction(n, "locate"), 3.0)
        x, y = data.get("screen_x"), data.get("screen_y")
        if x is None or y is None:
            return await self.click_ref(ref)
        try:
            await asyncio.to_thread(self._native_click, int(x), int(y))  # type: ignore[operator]
        except Exception as exc:
            return f"failed: native click ({exc})"
        return f"Clicked [{ref}] natively"

    async def type_ref(self, ref: str, text: str, press_enter: bool = False) -> str:
        return await self._by_ref("type", ref, lambda n: ExecuteDomAction(n, "type_into", text, press_enter))

    async def select_option(self, ref: str, option: str) -> str:
        return await self._by_ref("select", ref, lambda n: SelectOption(n, option))

    async def set_checked(self, ref: str, checked: bool = True) -> str:
        return await self._by_ref("set_checked", ref, lambda n: SetChecked(n, checked))

    async def press_key(self, key: str) -> str:
        return _describe(f"press {key}", await self._call(PressKey(key)))

    async def scroll(self, direction: str = "down", amount: int = 600) -> str:
        dy = _SCROLL_STEP.get(direction.lower(), 1) * int(amount)
        return _describe(f"scroll {direction}", await self._call(ScrollBy(dy)))

    async def go_back(self) -> str:
        return _describe("back", await self._call(History("back"), _SLOW["history"]))

    async def reload(self) -> str:
        return _describe("reload", await self._call(History("reload"), _SLOW["history"]))

    async def new_tab(self, url: str = "") -> str:
        ok = await asyncio.to_thread(self.bridge.new_tab, url or None)
        return f"new_tab -> {'ok' if ok else 'failed'}"

    async def close_tab(self) -> str:
        ok = await asyncio.to_thread(self.bridge.close_active_tab)
        return f"close_tab -> {'ok' if ok else 'failed'}"

    async def switch_tab(self, index: int) -> str:
        tabs = await asyncio.to_thread(self.bridge.list_tabs)
        if not 0 <= index < len(tabs):
            return f"switch_tab -> not_found: no tab {index}"
        data = await self._call(SwitchTabId(tabs[index].tab_id))
        return _describe(f"switch_tab {index}", data)

    async def wait_for(self, text: str, timeout_ms: int = 5000) -> str:
        data = await self._call(WaitFor(text, timeout_ms), timeout_ms / 1000 + 1.5)
        return _describe("wait_for", data)

    async def screenshot_jpeg(self) -> bytes:
        data = await self._call(Screenshot(), _SLOW["screenshot"])
        raw = data.get("jpeg_base64")
        return base64.b64decode(raw) if isinstance(raw, str) else b""

    async def scroll_at_gaze(
        self,
        gaze_x: float,
        gaze_y: float,
        direction: str = "down",
        amount_px: int = 520,
        continuous: str = "",
        win_origin: tuple[int, int] | None = None,
    ) -> dict[str, object]:
        ok = await asyncio.to_thread(
            self.bridge.scroll_page, gaze_x, gaze_y, direction, "normal", continuous
        )
        return {"ok": ok}
