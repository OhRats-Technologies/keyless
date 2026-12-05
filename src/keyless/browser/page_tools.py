"""Page-level browser actions driven through a Playwright `Page`."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote_plus

from playwright.async_api import Page

from keyless.browser.page_scripts import GAZE_SCROLL_JS

_NAV_PREFIXES = ("http://", "https://", "about:", "file:")


def normalize_url(url: str) -> str:
    clean = (url or "").strip()
    if not clean:
        raise ValueError("navigate requires a non-empty url")
    if not clean.startswith(_NAV_PREFIXES):
        clean = "https://" + clean
    return clean


def youtube_search_url(query: str) -> str:
    clean = (query or "").strip()
    if not clean:
        raise ValueError("search_youtube requires a non-empty query")
    return f"https://www.youtube.com/results?search_query={quote_plus(clean)}"


def web_search_url(query: str) -> str:
    clean = (query or "").strip()
    if not clean:
        raise ValueError("search_web requires a non-empty query")
    return f"https://www.google.com/search?q={quote_plus(clean)}"


async def click_ref(page: Page, ref: str, fallback_text: str = "") -> str:
    clean_ref = (ref or "").strip().strip("[]")
    if clean_ref:
        loc = page.locator(f'[data-keyless-ref="{clean_ref}"]').first
        if await loc.count() > 0:
            await loc.scroll_into_view_if_needed(timeout=2500)
            await loc.click(timeout=4000)
            await page.wait_for_timeout(350)
            return f"Clicked [{clean_ref}]"
    if fallback_text:
        loc = page.get_by_text(fallback_text.strip(), exact=False).first
        if await loc.count() > 0:
            await loc.scroll_into_view_if_needed(timeout=2500)
            await loc.click(timeout=4000)
            await page.wait_for_timeout(350)
            return f"Clicked text {fallback_text!r}"
    raise ValueError(
        f"Element ref {ref!r} not found. Pick an exact [eN] id from Interactive Elements (e.g. 'e5')."
    )


async def type_ref(page: Page, ref: str, text: str, press_enter: bool = False) -> str:
    clean_ref = (ref or "").strip().strip("[]")
    loc = None
    if clean_ref:
        cand = page.locator(f'[data-keyless-ref="{clean_ref}"]').first
        if await cand.count() > 0:
            loc = cand
    if loc is None:
        # Smart fallback: find a visible search or text input on the current page
        for sel in (
            'input[name="search_query"]',
            'input[type="search"]',
            '[role="searchbox"]',
            'input[type="text"]',
            'textarea',
            '[contenteditable="true"]',
        ):
            cand = page.locator(sel).first
            try:
                if await cand.count() > 0 and await cand.is_visible():
                    loc = cand
                    clean_ref = sel
                    break
            except Exception:
                continue
    if loc is None:
        raise ValueError(
            "No input element found for ref "
            f"{ref!r}. Use tool='search_youtube', tool='search_web', or tool='navigate' first."
        )
    await loc.scroll_into_view_if_needed(timeout=2500)
    await loc.click(timeout=3000)
    try:
        await loc.fill(text, timeout=2500)
    except Exception:
        await page.keyboard.press("Control+a")
        await page.keyboard.type(text, delay=8)
    if press_enter:
        await page.keyboard.press("Enter")
        await page.wait_for_timeout(500)
    return f"Typed into [{clean_ref}]" + (" and pressed Enter" if press_enter else "")


async def select_option(page: Page, ref: str, option: str) -> str:
    """Choose a native select option by its visible label or value."""
    clean_ref = (ref or "").strip().strip("[]")
    query = (option or "").strip()
    if not clean_ref or not query:
        raise ValueError("select_option requires an element ref and option text")
    select = page.locator(f'[data-keyless-ref="{clean_ref}"]').first
    if await select.count() == 0:
        raise ValueError(f"Dropdown ref {ref!r} was not found in the current page snapshot")

    options = await select.locator("option").evaluate_all(
        """nodes => nodes.map(node => ({
          label: (node.label || node.textContent || "").trim(),
          value: node.value
        }))"""
    )
    normalized = query.casefold()
    exact = []
    for item in options:
        label = str(item.get("label") or "").casefold()
        value = str(item.get("value") or "").casefold()
        if normalized in (label, value):
            exact.append(item)
    matches = exact or [
        item
        for item in options
        if normalized in str(item.get("label") or "").casefold()
        or normalized in str(item.get("value") or "").casefold()
    ]
    values = {str(item.get("value") or "") for item in matches}
    if len(values) != 1:
        raise ValueError(
            f"Dropdown option {option!r} matched {len(values)} choices; specify a more exact option."
        )
    value = next(iter(values))
    await select.select_option(value=value, timeout=4000)
    return f"Selected {query!r} in [{clean_ref}]"


async def set_checked(page: Page, ref: str, checked: bool = True) -> str:
    """Set a native checkbox or radio control to an explicit state."""
    clean_ref = (ref or "").strip().strip("[]")
    if not clean_ref:
        raise ValueError("set_checked requires an element ref")
    control = page.locator(f'[data-keyless-ref="{clean_ref}"]').first
    if await control.count() == 0:
        raise ValueError(f"Control ref {ref!r} was not found in the current page snapshot")
    is_native = await control.evaluate(
        "el => el.matches('input[type=checkbox], input[type=radio]')"
    )
    if is_native:
        if checked:
            await control.check(timeout=4000)
        else:
            await control.uncheck(timeout=4000)
    else:
        role = await control.get_attribute("role")
        current_state = await control.get_attribute("aria-checked")
        if role not in ("checkbox", "switch") or current_state not in ("true", "false"):
            raise ValueError(f"Element [{clean_ref}] is not a checkbox or switch")
        if (current_state == "true") != checked:
            await control.click(timeout=4000)
    state = "checked" if checked else "unchecked"
    return f"Set [{clean_ref}] to {state}"


async def press_key(page: Page, key: str) -> str:
    await page.keyboard.press(key)
    await page.wait_for_timeout(150)
    return f"Pressed {key}"


async def scroll_at_gaze(
    page: Page,
    gaze_x: float,
    gaze_y: float,
    direction: str = "down",
    amount_px: int = 520,
    continuous: str = "",
    win_origin: tuple[int, int] | None = None,
) -> dict[str, Any]:
    return await page.evaluate(
        GAZE_SCROLL_JS,
        {
            "gazeX": float(gaze_x),
            "gazeY": float(gaze_y),
            "winX": win_origin[0] if win_origin is not None else None,
            "winY": win_origin[1] if win_origin is not None else None,
            "direction": direction,
            "amountPx": int(amount_px),
            "continuous": continuous,
        },
    )


async def scroll(page: Page, direction: str = "down", amount: int = 600) -> str:
    delta = -abs(amount) if direction == "up" else abs(amount)
    await page.mouse.wheel(0, delta)
    await page.wait_for_timeout(250)
    return f"Scrolled {direction} by {abs(delta)}px"


async def go_back(page: Page) -> str:
    await page.go_back(wait_until="domcontentloaded", timeout=8000)
    return f"Went back to {page.url}"


async def screenshot_jpeg(page: Page) -> bytes:
    return await page.screenshot(type="jpeg", quality=72)
