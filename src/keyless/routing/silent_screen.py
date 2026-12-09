"""Cross-platform screen, accessibility (AT-SPI / AX), and Chrome/Firefox DOM state snapshot."""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

_BROWSER_APPS = (
    "firefox",
    "chrome",
    "chromium",
    "brave",
    "edge",
    "arc",
    "safari",
    "zen",
    "vivaldi",
    "opera",
    "librewolf",
    "waterfox",
    "floorp",
)


@dataclass(frozen=True)
class ScreenStateSnapshot:
    """Structured snapshot of the user's active screen, UI tree, browser, and gaze."""

    active_app: str = ""
    window_title: str = ""
    gaze_xy: tuple[float, float] | None = None
    browser_url: str = ""
    browser_title: str = ""
    open_tabs: tuple[str, ...] = ()
    ui_elements: tuple[dict[str, Any], ...] = ()
    screenshot_jpeg: bytes | None = None


def element_distance(el: dict[str, Any], gaze_xy: tuple[float, float] | None) -> float:
    if gaze_xy is None:
        return 0.0
    if el.get("dist_px") is not None:
        try:
            return float(el["dist_px"])
        except (TypeError, ValueError):
            pass
    cx, cy = el.get("x"), el.get("y")
    if cx is None or cy is None:
        return 1e9
    return math.hypot(float(cx) - gaze_xy[0], float(cy) - gaze_xy[1])


def _is_browser_app(active_app: str, targeting: Any | None) -> bool:
    low = (active_app or "").lower()
    if any(name in low for name in _BROWSER_APPS):
        return True
    if not low and targeting is not None:
        fn = getattr(targeting, "is_browser_focused", None) or getattr(
            targeting, "_is_firefox_active", None
        )
        if callable(fn):
            try:
                return bool(fn())
            except Exception:
                return False
    return False


def _collect_accessibility_elements(ax_bridge: Any) -> tuple[str, str, list[dict[str, Any]]]:
    active_app = ""
    window_title = ""
    elements: list[dict[str, Any]] = []
    try:
        app_name, win_title = ax_bridge.get_active_window_info()
        active_app = str(app_name or "").strip()
        window_title = str(win_title or "").strip()
    except Exception as exc:
        logger.debug("Accessibility active window lookup failed: %s", exc)
    try:
        nodes = ax_bridge.scan_active_window(max_nodes=100)
        for node in nodes or ():
            label = str(getattr(node, "name", "") or getattr(node, "description", "") or "").strip()
            if not label or "keyless hud" in label.lower():
                continue
            is_clickable = bool(getattr(node, "is_clickable", True))
            is_editable = bool(getattr(node, "is_editable", False))
            if not is_clickable and not is_editable:
                continue

            cx = getattr(node, "cx", getattr(node, "center_x", None))
            cy = getattr(node, "cy", getattr(node, "center_y", None))
            w = getattr(node, "w", None)
            h = getattr(node, "h", None)
            if cx is None and hasattr(node, "x") and hasattr(node, "width"):
                w = int(getattr(node, "width", 0))
                h = int(getattr(node, "height", 0))
                cx = int(node.x + w * 0.5)
                cy = int(node.y + h * 0.5)

            if w is not None and h is not None:
                wi, hi = int(w), int(h)
                if wi <= 2 or hi <= 2 or (wi > 1100 and hi > 700):
                    continue
            if cx is not None and cy is not None and int(cx) <= 0 and int(cy) <= 0:
                continue

            el: dict[str, Any] = {
                "source": "desktop",
                "label": label[:80],
                "role": str(getattr(node, "role", "") or "").strip(),
                "x": int(cx) if cx is not None else None,
                "y": int(cy) if cy is not None else None,
                "is_editable": is_editable,
            }
            if w is not None and h is not None:
                el["w"] = int(w)
                el["h"] = int(h)
            node_id = str(getattr(node, "node_id", "") or "").strip()
            if node_id:
                el["node_id"] = node_id
            elements.append(el)
    except Exception as exc:
        logger.debug("Accessibility scan failed: %s", exc)
    return active_app, window_title, elements


def _collect_browser_dom_elements(
    bridge: Any,
    gaze_xy: tuple[float, float] | None,
    targeting: Any | None,
    monitor_rect: tuple[int, int, int, int] | None,
) -> list[dict[str, Any]]:
    elements: list[dict[str, Any]] = []
    try:
        gx, gy = gaze_xy if gaze_xy is not None else (0.0, 0.0)
        if monitor_rect is not None:
            mon_x, mon_y, mon_w, mon_h = monitor_rect
        elif targeting is not None and hasattr(targeting, "monitor_rect"):
            mon_x, mon_y, mon_w, mon_h = targeting.monitor_rect(gx, gy)
        else:
            mon_x, mon_y, mon_w, mon_h = (0, 0, 0, 0)
        try:
            dom_items = bridge.get_dom_candidates(gx, gy, mon_x, mon_y, mon_w, mon_h)
        except TypeError:
            dom_items = bridge.get_dom_candidates(gx, gy)
        for cand in dom_items or ():
            label = str(
                getattr(cand, "primary_label", "")
                or getattr(cand, "visible_text", "")
                or getattr(cand, "aria_label", "")
                or getattr(cand, "text", "")
                or getattr(cand, "label", "")
                or ""
            ).strip()
            if not label:
                continue
            sx = getattr(cand, "screen_x", getattr(cand, "global_x", getattr(cand, "x", None)))
            sy = getattr(cand, "screen_y", getattr(cand, "global_y", getattr(cand, "y", None)))
            el: dict[str, Any] = {
                "source": "browser",
                "label": label[:80],
                "role": str(getattr(cand, "role", "") or getattr(cand, "tag", "") or "link").strip(),
                "x": int(sx) if sx is not None else None,
                "y": int(sy) if sy is not None else None,
                "is_editable": bool(getattr(cand, "is_editable", False)),
            }
            if getattr(cand, "dom_id", None) is not None:
                el["dom_id"] = int(cand.dom_id)
            if getattr(cand, "gaze_dist_px", None) is not None:
                el["dist_px"] = int(round(float(cand.gaze_dist_px)))
            elements.append(el)
    except Exception as exc:
        logger.debug("Browser DOM candidate lookup failed: %s", exc)
    return elements


def _collect_ocr_and_crop(
    targeting: Any,
    gaze_xy: tuple[float, float] | None,
    include_screenshot: bool,
) -> tuple[list[dict[str, Any]], bytes | None]:
    detector = getattr(targeting, "detector", None)
    if detector is None:
        return [], None
    elements: list[dict[str, Any]] = []
    screenshot_jpeg: bytes | None = None
    try:
        screen_w = int(getattr(targeting, "screen_w", 1920))
        screen_h = int(getattr(targeting, "screen_h", 1080))
        gx, gy = gaze_xy if gaze_xy is not None else (screen_w * 0.5, screen_h * 0.5)
        snap = detector.capture_and_annotate(
            gaze_x=gx,
            gaze_y=gy,
            screen_w=screen_w,
            screen_h=screen_h,
            crop_w=int(getattr(targeting, "crop_w", 680)),
            crop_h=int(getattr(targeting, "crop_h", 480)),
            max_som_boxes=24,
        )
        for box in getattr(snap, "boxes", ()) or ():
            label = str(getattr(box, "label", "") or getattr(box, "text", "") or "").strip()
            if not label:
                continue
            cx, cy = box.center_xy() if hasattr(box, "center_xy") else (None, None)
            el: dict[str, Any] = {
                "source": "ocr",
                "label": label[:80],
                "role": str(getattr(box, "kind", "ui") or "ui"),
                "x": int(cx) if cx is not None else None,
                "y": int(cy) if cy is not None else None,
            }
            if hasattr(box, "width") and hasattr(box, "height"):
                el["w"] = int(box.width)
                el["h"] = int(box.height)
            elements.append(el)
        if include_screenshot:
            raw_jpeg = getattr(snap, "annotated_jpeg", None) or getattr(snap, "jpeg_bytes", None)
            if isinstance(raw_jpeg, (bytes, bytearray)):
                screenshot_jpeg = bytes(raw_jpeg)
            else:
                bgr = getattr(snap, "annotated_bgr", None)
                if bgr is None:
                    bgr = getattr(snap, "crop_bgr", None)
                if bgr is not None:
                    try:
                        import cv2

                        ok, enc = cv2.imencode(".jpg", bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 72])
                        if ok:
                            screenshot_jpeg = enc.tobytes()
                    except Exception:
                        pass
    except Exception as exc:
        logger.debug("Screen crop / OCR capture failed: %s", exc)
    return elements, screenshot_jpeg


def collect_screen_state(
    *,
    gaze_xy: tuple[float, float] | None = None,
    targeting: Any | None = None,
    desktop_atspi: Any | None = None,
    browser_bridge: Any | None = None,
    firefox_bridge: Any | None = None,
    monitor_rect: tuple[int, int, int, int] | None = None,
    include_screenshot: bool = False,
    allow_ocr_fallback: bool = True,
    max_elements: int = 20,
) -> ScreenStateSnapshot:
    """Gather active window, Chrome/Firefox DOM & tabs, Linux AT-SPI / macOS AX nodes, and optional crop."""
    ax_bridge = desktop_atspi if desktop_atspi is not None else getattr(targeting, "desktop_atspi", None)
    bridge = (
        browser_bridge
        if browser_bridge is not None
        else (firefox_bridge if firefox_bridge is not None else getattr(targeting, "dom_bridge", None))
    )

    active_app = ""
    window_title = ""
    browser_url = ""
    browser_title = ""
    open_tabs: list[str] = []
    elements: list[dict[str, Any]] = []
    screenshot_jpeg: bytes | None = None

    if ax_bridge is not None and getattr(ax_bridge, "available", True):
        active_app, window_title, ax_els = _collect_accessibility_elements(ax_bridge)
        elements.extend(ax_els)

    bridge_connected = bool(bridge is not None and getattr(bridge, "is_connected", False))
    if bridge_connected:
        try:
            tab = bridge.get_active_tab()
            if tab is not None:
                browser_url = str(getattr(tab, "url", "") or "").strip()
                browser_title = str(getattr(tab, "title", "") or "").strip()
        except Exception as exc:
            logger.debug("Browser active tab lookup failed: %s", exc)
        try:
            for tab in (bridge.list_tabs() or ())[:12]:
                title = str(getattr(tab, "title", "") or "").strip()
                if title:
                    open_tabs.append(title[:60])
        except Exception as exc:
            logger.debug("Browser tab list failed: %s", exc)
        if _is_browser_app(active_app, targeting):
            elements.extend(_collect_browser_dom_elements(bridge, gaze_xy, targeting, monitor_rect))

    if targeting is not None and (include_screenshot or (allow_ocr_fallback and not elements)):
        ocr_els, screenshot_jpeg = _collect_ocr_and_crop(targeting, gaze_xy, include_screenshot)
        elements.extend(ocr_els)

    source_rank = {"browser": 0, "desktop": 1, "ocr": 2}
    deduped: list[dict[str, Any]] = []
    seen_labels: set[str] = set()
    ordered = sorted(
        elements,
        key=lambda item: (
            element_distance(item, gaze_xy),
            source_rank.get(str(item.get("source", "")), 3),
        ),
    )
    for el in ordered:
        key = str(el.get("label", "")).strip().lower()
        if not key or key in seen_labels:
            continue
        seen_labels.add(key)
        item = dict(el)
        if gaze_xy is not None and item.get("x") is not None and item.get("y") is not None:
            item["dist_px"] = int(round(element_distance(item, gaze_xy)))
        deduped.append(item)
        if len(deduped) >= max_elements:
            break

    return ScreenStateSnapshot(
        active_app=active_app,
        window_title=window_title,
        gaze_xy=gaze_xy,
        browser_url=browser_url,
        browser_title=browser_title,
        open_tabs=tuple(open_tabs),
        ui_elements=tuple(deduped),
        screenshot_jpeg=screenshot_jpeg,
    )



import json
import re


def strip_json_fences(text: str) -> str:
    cleaned = text.strip()
    match = re.match(r"^```[a-zA-Z0-9_-]*\n(.*?)\n```$", cleaned, flags=re.DOTALL)
    if match:
        return match.group(1).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        return cleaned[start : end + 1]
    return cleaned


def build_silent_prompts(
    snapshot: ScreenStateSnapshot,
    mode: str,
    *,
    recent_actions: list[str],
    rejected_summaries: list[str],
) -> tuple[str, str]:
    mode_guidance = (
        "The user requested NAVIGATION mode. Rank up to 3 helpful navigation actions "
        "(switch_tab, next_tab, prev_tab, scroll, go_back, go_forward, next_window, "
        "prev_window, new_tab, focus_app, or click_target on a navigation link/menu near gaze)."
        if mode == "navigate"
        else "Rank up to 3 most likely next actions at or near the user's gaze "
        "(click_target on a nearby element, type_into a field, media play/pause, or scroll). "
        "Prefer elements with smaller `dist_px`."
    )
    system = (
        "You are Keyless Silent Mode, a pure LLM hands-free assistant for a user in public "
        "controlling their computer with eye gaze, long blinks, and subtle head angles.\n"
        f"{mode_guidance}\n"
        "Return ONLY valid JSON with key `proposals`: a ranked list of 1 to 3 objects, each with:\n"
        '- "summary": concise human-readable action (2 to 7 words)\n'
        '- "destructive": true if the action is destructive or irreversible (deleting, discarding, closing unsaved work, sending email/payment, signing out), otherwise false\n'
        '- "action": structured intent object using one of:\n'
        '  {"intent": "click_target", "element_id": <int 1..N from nearby_ui_elements>, "target": "<label>", "button": "left|right|double"}\n'
        '  {"intent": "click_here", "button": "left|right|double"}\n'
        '  {"intent": "type_into", "element_id": <int 1..N>, "target": "<label>", "text": "<text>"}\n'
        '  {"intent": "scroll", "direction": "down|up|left|right|top|bottom", "amount": "small|normal|large"}\n'
        '  {"intent": "switch_tab", "target": "<tab title>"}\n'
        '  {"intent": "next_tab" | "prev_tab" | "new_tab" | "close_tab" | "go_back" | "go_forward" | "reload"}\n'
        '  {"intent": "next_window" | "prev_window" | "close_window" | "minimize_window" | "maximize_window"}\n'
        '  {"intent": "focus_app", "target": "<app>"}\n'
        '  {"intent": "key_press", "key": "enter|escape|tab|space|backspace|copy|paste|undo|redo"}\n'
        '  {"intent": "media", "action": "play|pause|mute|unmute|fullscreen|exit_fullscreen"}\n'
        '- "rationale": brief 1-line reason.\n'
        "CRITICAL: Never repeat any rejected action listed in `rejected_actions`. "
        "Whenever clicking a control in `nearby_ui_elements`, always include its exact integer `element_id`."
    )
    numbered_elements = [
        {
            "id": idx,
            **{
                k: v
                for k, v in el.items()
                if k in ("source", "label", "role", "dist_px", "is_editable") and v is not None
            },
        }
        for idx, el in enumerate(snapshot.ui_elements[:18], start=1)
    ]
    state_payload = {
        "mode": mode,
        "active_app": snapshot.active_app,
        "window_title": snapshot.window_title,
        "gaze_xy": [int(snapshot.gaze_xy[0]), int(snapshot.gaze_xy[1])]
        if snapshot.gaze_xy is not None
        else None,
        "browser_url": snapshot.browser_url[:140],
        "browser_title": snapshot.browser_title[:80],
        "open_tabs": list(snapshot.open_tabs[:10]),
        "nearby_ui_elements": numbered_elements,
        "recent_actions": list(recent_actions),
        "rejected_actions": list(rejected_summaries),
    }
    return system, "Current desktop state:\n" + json.dumps(state_payload, ensure_ascii=True)


__all__ = [
    "ScreenStateSnapshot",
    "build_silent_prompts",
    "collect_screen_state",
    "element_distance",
    "strip_json_fences",
]
