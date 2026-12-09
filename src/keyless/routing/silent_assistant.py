"""Screen- and state-aware silent LLM assistant controlled by long blinks and head angles."""

from __future__ import annotations

import json
import logging
import math
import re
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from keyless.vision.blink_gestures import BlinkEvent, BlinkGesture

logger = logging.getLogger(__name__)

_NAV_FALLBACK_SEQUENCE: tuple[tuple[str, str], ...] = (
    ("Scroll down", "scroll down"),
    ("Scroll up", "scroll up"),
    ("Next tab", "next tab"),
    ("Previous tab", "previous tab"),
    ("Go back", "back"),
    ("Next window", "next window"),
    ("New tab", "new tab"),
)

_BLINK_HINT = "Long blink: Yes | Head L: Next option | Head R: Navigate | Head U/D: Scroll"
_CONFIRM_HINT = "Long blink again: CONFIRM | Head L: Cancel"

_DESTRUCTIVE_RE = re.compile(
    r"\b("
    r"delete|remove|discard|trash|erase|wipe|format|uninstall|destroy|purge|"
    r"close\s+window|close\s+app|quit|shut\s*down|restart|reboot|"
    r"log\s*out|sign\s*out|deactivate|"
    r"pay\s*now|purchase|buy\s*now|place\s+order|confirm\s+payment|checkout|transfer\s+funds|"
    r"force\s+push|reset\s+all|send\s+email|send\s+message|publish"
    r")\b",
    re.IGNORECASE,
)

_FIREFOX_APPS = ("firefox", "zen", "librewolf", "waterfox", "floorp")


def is_destructive_action(command: str, summary: str = "") -> bool:
    """Return True if an action looks destructive or irreversible and needs two-step confirmation."""
    combined = f"{command} {summary}".strip()
    if not combined:
        return False
    return bool(_DESTRUCTIVE_RE.search(combined))


@dataclass(frozen=True)
class SilentProposal:
    """One concrete desktop/browser action suggested by the silent assistant."""

    summary: str
    command: str
    mode: str = "act"
    rationale: str = ""
    created_at_s: float = 0.0
    gaze_xy: tuple[float, float] | None = None
    target_xy: tuple[int, int] | None = None
    target_size: tuple[int, int] | None = None
    dom_id: int | None = None
    node_id: str = ""
    destructive: bool = False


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


@dataclass(frozen=True)
class SilentActionOutcome:
    """Result of handling a blink/head gesture or gaze dwell event."""

    kind: str  # "proposed" | "confirm" | "executed" | "reconsidered" | "navigate" | "noop" | "error"
    detail: str
    proposal: SilentProposal | None = None
    dispatch_route: str = ""


def _strip_json_fences(text: str) -> str:
    cleaned = text.strip()
    match = re.match(r"^```[a-zA-Z0-9_-]*\n(.*?)\n```$", cleaned, flags=re.DOTALL)
    if match:
        return match.group(1).strip()
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        return cleaned[start : end + 1]
    return cleaned


def _element_distance(el: dict[str, Any], gaze_xy: tuple[float, float] | None) -> float:
    if gaze_xy is None:
        return 0.0
    if el.get("dist_px") is not None:
        try:
            return float(el["dist_px"])
        except (TypeError, ValueError):
            pass
    cx = el.get("x")
    cy = el.get("y")
    if cx is None or cy is None:
        return 1e9
    return math.hypot(float(cx) - gaze_xy[0], float(cy) - gaze_xy[1])


def _looks_like_firefox(active_app: str, vlm_clicker: Any | None) -> bool:
    low = (active_app or "").lower()
    if any(name in low for name in _FIREFOX_APPS):
        return True
    if not low and vlm_clicker is not None:
        check = getattr(vlm_clicker, "_is_firefox_active", None)
        if callable(check):
            try:
                return bool(check())
            except Exception:
                return False
    return False


def collect_screen_state(
    *,
    gaze_xy: tuple[float, float] | None = None,
    desktop_atspi: Any | None = None,
    firefox_bridge: Any | None = None,
    vlm_clicker: Any | None = None,
    monitor_rect: tuple[int, int, int, int] | None = None,
    include_screenshot: bool = False,
    allow_ocr_fallback: bool = True,
    max_elements: int = 20,
) -> ScreenStateSnapshot:
    """Gather active window, browser DOM/tabs, AT-SPI nodes, and optional foveated screen crop.

    Fixes real coordinate extraction for `DesktopAccessibleNode` (`cx`/`cy`/`w`/`h`/`node_id`)
    and passes exact monitor rects into `firefox_bridge.get_dom_candidates(...)`.
    """
    active_app = ""
    window_title = ""
    browser_url = ""
    browser_title = ""
    open_tabs: list[str] = []
    elements: list[dict[str, Any]] = []
    screenshot_jpeg: bytes | None = None

    if desktop_atspi is not None:
        try:
            app_name, win_title = desktop_atspi.get_active_window_info()
            active_app = str(app_name or "").strip()
            window_title = str(win_title or "").strip()
        except Exception as exc:
            logger.debug("AT-SPI active window lookup failed: %s", exc)
        try:
            nodes = desktop_atspi.scan_active_window(max_nodes=100)
            for node in nodes or ():
                label = str(getattr(node, "name", "") or getattr(node, "description", "") or "").strip()
                if not label or "keyless hud" in label.lower():
                    continue
                is_clickable = bool(getattr(node, "is_clickable", True))
                is_editable = bool(getattr(node, "is_editable", False))
                if not is_clickable and not is_editable:
                    continue

                # DesktopAccessibleNode uses cx/cy/w/h; keep center_x/center_y fallback for mocks
                cx = getattr(node, "cx", None)
                cy = getattr(node, "cy", None)
                w = getattr(node, "w", None)
                h = getattr(node, "h", None)
                if cx is None:
                    cx = getattr(node, "center_x", None)
                if cy is None:
                    cy = getattr(node, "center_y", None)
                if cx is None and hasattr(node, "x") and hasattr(node, "width"):
                    w = int(getattr(node, "width", 0))
                    h = int(getattr(node, "height", 0))
                    cx = int(node.x + w * 0.5)
                    cy = int(node.y + h * 0.5)

                # Filter out giant root containers or unpositioned (0, 0) invisible widgets
                if w is not None and h is not None:
                    wi, hi = int(w), int(h)
                    if wi <= 2 or hi <= 2:
                        continue
                    if wi > 1100 and hi > 700:
                        continue
                if cx is not None and cy is not None and int(cx) <= 0 and int(cy) <= 0:
                    continue

                role = str(getattr(node, "role", "") or "").strip()
                node_id = str(getattr(node, "node_id", "") or "").strip()
                el: dict[str, Any] = {
                    "source": "desktop",
                    "label": label[:80],
                    "role": role,
                    "x": int(cx) if cx is not None else None,
                    "y": int(cy) if cy is not None else None,
                    "is_editable": is_editable,
                }
                if w is not None and h is not None:
                    el["w"] = int(w)
                    el["h"] = int(h)
                if node_id:
                    el["node_id"] = node_id
                elements.append(el)
        except Exception as exc:
            logger.debug("AT-SPI scan failed: %s", exc)

    firefox_connected = bool(firefox_bridge is not None and getattr(firefox_bridge, "is_connected", False))
    firefox_active = firefox_connected and _looks_like_firefox(active_app, vlm_clicker)

    if firefox_connected:
        try:
            tab = firefox_bridge.get_active_tab()
            if tab is not None:
                browser_url = str(getattr(tab, "url", "") or "").strip()
                browser_title = str(getattr(tab, "title", "") or "").strip()
        except Exception as exc:
            logger.debug("Firefox active tab lookup failed: %s", exc)
        try:
            tabs = firefox_bridge.list_tabs()
            for tab in (tabs or ())[:12]:
                title = str(getattr(tab, "title", "") or "").strip()
                if title:
                    open_tabs.append(title[:60])
        except Exception as exc:
            logger.debug("Firefox tab list failed: %s", exc)

    if firefox_active:
        try:
            gx, gy = gaze_xy if gaze_xy is not None else (0.0, 0.0)
            if monitor_rect is not None:
                mon_x, mon_y, mon_w, mon_h = monitor_rect
            elif vlm_clicker is not None and hasattr(vlm_clicker, "_monitor_rect"):
                mon_x, mon_y, mon_w, mon_h = vlm_clicker._monitor_rect(gx, gy)
            else:
                mon_x, mon_y, mon_w, mon_h = (0, 0, 0, 0)
            try:
                dom_items = firefox_bridge.get_dom_candidates(gx, gy, mon_x, mon_y, mon_w, mon_h)
            except TypeError:
                dom_items = firefox_bridge.get_dom_candidates(gx, gy)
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
                role = str(getattr(cand, "role", "") or getattr(cand, "tag", "") or "link").strip()
                sx = getattr(cand, "screen_x", getattr(cand, "global_x", getattr(cand, "x", None)))
                sy = getattr(cand, "screen_y", getattr(cand, "global_y", getattr(cand, "y", None)))
                el = {
                    "source": "browser",
                    "label": label[:80],
                    "role": role,
                    "x": int(sx) if sx is not None else None,
                    "y": int(sy) if sy is not None else None,
                    "is_editable": bool(getattr(cand, "is_editable", False)),
                }
                dom_id = getattr(cand, "dom_id", None)
                if dom_id is not None:
                    el["dom_id"] = int(dom_id)
                gdist = getattr(cand, "gaze_dist_px", None)
                if gdist is not None:
                    el["dist_px"] = int(round(float(gdist)))
                elements.append(el)
        except Exception as exc:
            logger.debug("Firefox DOM candidate lookup failed: %s", exc)

    need_capture = include_screenshot or (allow_ocr_fallback and not elements)
    if need_capture and vlm_clicker is not None and getattr(vlm_clicker, "detector", None) is not None:
        try:
            detector = vlm_clicker.detector
            gx, gy = gaze_xy if gaze_xy is not None else (
                float(getattr(vlm_clicker, "screen_w", 1920)) * 0.5,
                float(getattr(vlm_clicker, "screen_h", 1080)) * 0.5,
            )
            snap = detector.capture_and_annotate(
                gaze_x=gx,
                gaze_y=gy,
                screen_w=int(getattr(vlm_clicker, "screen_w", 1920)),
                screen_h=int(getattr(vlm_clicker, "screen_h", 1080)),
                crop_w=int(getattr(vlm_clicker, "crop_w", 680)),
                crop_h=int(getattr(vlm_clicker, "crop_h", 480)),
                max_som_boxes=24,
            )
            for box in getattr(snap, "boxes", ()) or ():
                label = str(getattr(box, "label", "") or getattr(box, "text", "") or "").strip()
                if not label:
                    continue
                cx, cy = box.center_xy() if hasattr(box, "center_xy") else (None, None)
                el = {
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

    # Prefer browser DOM over duplicate desktop/OCR entries at the same label, sorted nearest to gaze
    source_rank = {"browser": 0, "desktop": 1, "ocr": 2}
    deduped: list[dict[str, Any]] = []
    seen_labels: set[str] = set()
    ordered = sorted(
        elements,
        key=lambda item: (
            _element_distance(item, gaze_xy),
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
            item["dist_px"] = int(round(_element_distance(item, gaze_xy)))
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


class SilentBlinkAssistant:
    """Propose -> Blink/Head -> Act controller for mistake-free, speech-free computer use."""

    def __init__(
        self,
        *,
        router: Any,
        state_reader: Callable[..., ScreenStateSnapshot],
        llm_agent: Any | None = None,
        vlm_provider: Any | None = None,
        firefox_bridge: Any | None = None,
        desktop_atspi: Any | None = None,
        on_display: Callable[..., None] | None = None,
        on_action_executed: Callable[[SilentProposal, str, str], None] | None = None,
        proposal_ttl_s: float = 25.0,
        confirm_ttl_s: float = 10.0,
        dwell_replace_distance_px: float = 240.0,
        provider_check_ttl_s: float = 25.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.router = router
        self.state_reader = state_reader
        self.llm_agent = llm_agent
        self.vlm_provider = vlm_provider
        self.firefox_bridge = firefox_bridge
        self.desktop_atspi = desktop_atspi
        self.on_display = on_display
        self.on_action_executed = on_action_executed
        self.proposal_ttl_s = float(proposal_ttl_s)
        self.confirm_ttl_s = float(confirm_ttl_s)
        self.dwell_replace_distance_px = float(dwell_replace_distance_px)
        self._provider_check_ttl_s = float(provider_check_ttl_s)
        self._clock = clock

        self.current_proposal: SilentProposal | None = None
        self.candidate_queue: deque[SilentProposal] = deque()
        self.mode: str = "act"
        self.recent_actions: deque[str] = deque(maxlen=6)
        self.rejected_commands: list[str] = []
        self._pending_confirm_until: float = 0.0
        self._last_context_label: str = ""
        self._provider_ready_cache: dict[int, tuple[float, bool]] = {}

    def _publish(self, text: str, meta: dict[str, Any] | None = None) -> None:
        if self.on_display is None:
            return
        try:
            self.on_display(text, "silent_blink", meta or {})
        except TypeError:
            self.on_display(text, "silent_blink")

    def announce_ready(self) -> None:
        """Show an immediate on-screen banner when Silent Mode starts."""
        self._publish(
            f"Silent mode active | {_BLINK_HINT}",
            meta={
                "mode": "ready",
                "primary": "Silent mode active",
                "alternatives": [],
                "context": "Look at any button or long-blink to start",
                "hint": _BLINK_HINT,
                "persistent": True,
            },
        )

    @staticmethod
    def _context_label(snapshot: ScreenStateSnapshot) -> str:
        app = snapshot.active_app.strip()
        title = (snapshot.browser_title or snapshot.window_title or "").strip()
        if app and title:
            return f"{app} · {title[:44]}"
        return (title or app)[:50]

    def _target_meta(self, proposal: SilentProposal | None) -> dict[str, Any] | None:
        if proposal is None or proposal.target_xy is None:
            return None
        tx, ty = proposal.target_xy
        tw, th = proposal.target_size if proposal.target_size is not None else (0, 0)
        return {
            "x": int(tx),
            "y": int(ty),
            "w": int(tw),
            "h": int(th),
            "label": proposal.summary[:34],
            "destructive": bool(proposal.destructive),
        }

    def _publish_proposal(self, proposal: SilentProposal, *, confirm: bool = False) -> None:
        prefix = "Confirm" if confirm else ("Navigate" if proposal.mode == "navigate" else "Proposed")
        hint = _CONFIRM_HINT if confirm else _BLINK_HINT
        alts = [item.summary for item in list(self.candidate_queue)[:2]]
        text = f"{prefix}: {proposal.summary} | {hint}"
        meta: dict[str, Any] = {
            "mode": "confirm" if confirm else proposal.mode,
            "primary": proposal.summary,
            "command": proposal.command,
            "alternatives": alts,
            "context": self._last_context_label,
            "hint": hint,
            "destructive": bool(proposal.destructive),
            "persistent": True,
        }
        target = self._target_meta(proposal)
        if target is not None:
            meta["target"] = target
        self._publish(text, meta=meta)

    def _is_proposal_fresh(self) -> bool:
        if self.current_proposal is None:
            return False
        return (self._clock() - self.current_proposal.created_at_s) <= self.proposal_ttl_s

    def _is_confirm_armed(self) -> bool:
        return (
            self.current_proposal is not None
            and self._pending_confirm_until > 0.0
            and self._clock() <= self._pending_confirm_until
        )

    def _clear_confirm(self) -> None:
        self._pending_confirm_until = 0.0

    def _provider_is_ready(self, provider: Any | None) -> bool:
        """Fast cached readiness probe so offline Ollama/API providers never stall for 20s."""
        if provider is None:
            return False
        status_fn = getattr(provider, "status", None)
        if not callable(status_fn):
            return True
        now = self._clock()
        key = id(provider)
        cached = self._provider_ready_cache.get(key)
        if cached is not None and (now - cached[0]) < self._provider_check_ttl_s:
            return cached[1]
        try:
            st = status_fn()
            ready = bool(getattr(st, "ready", True))
        except Exception:
            ready = False
        self._provider_ready_cache[key] = (now, ready)
        return ready

    def _mark_provider_unready(self, provider: Any | None) -> None:
        if provider is not None:
            self._provider_ready_cache[id(provider)] = (self._clock(), False)

    def _build_prompts(self, snapshot: ScreenStateSnapshot, mode: str) -> tuple[str, str]:
        mode_guidance = (
            "The user explicitly requested NAVIGATION mode. Rank 3 helpful navigation actions: "
            "`go to tab <name>`, `next tab`, `previous tab`, `scroll down`, `scroll up`, "
            "`back`, `forward`, `next window`, `previous window`, `new tab`, `focus <app>`, "
            "or clicking a clear navigation link/menu near gaze."
            if mode == "navigate"
            else "Rank up to 3 most likely next actions at or near the user's gaze "
            "(clicking a nearby button/link/field, playing/pausing media, or scrolling). "
            "Prefer elements with smaller `dist_px`."
        )
        system = (
            "You are Keyless Silent Mode, a precision hands-free assistant for a user in public "
            "who cannot speak and controls their computer with eye gaze, long blinks, and subtle head angles.\n"
            f"{mode_guidance}\n"
            "Return ONLY valid JSON with key `proposals`: a ranked list of 1 to 3 objects, each with:\n"
            '- "summary": concise human-readable action (2 to 7 words)\n'
            '- "command": a single Keyless router command string chosen from:\n'
            '  "click <exact label>", "click", "double click <exact label>", "right click <exact label>", '
            '"type <text>", "type <text> in <field>", "scroll down", "scroll up", '
            '"scroll to top", "scroll to bottom", "next tab", "previous tab", '
            '"go to tab <name>", "new tab", "close tab", "back", "forward", '
            '"focus <app>", "next window", "previous window", "enter", '
            '"escape", "tab", "space", "play", "pause"\n'
            '- "rationale": brief 1-line reason.\n'
            "CRITICAL: Never repeat any command in `rejected_commands`. "
            "Use exact element labels from `nearby_ui_elements` whenever clicking a UI control."
        )
        compact_elements = [
            {
                k: v
                for k, v in el.items()
                if k in ("source", "label", "role", "dist_px", "is_editable") and v is not None
            }
            for el in snapshot.ui_elements[:14]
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
            "nearby_ui_elements": compact_elements,
            "recent_actions": list(self.recent_actions),
            "rejected_commands": list(self.rejected_commands),
        }
        user = "Current desktop state:\n" + json.dumps(state_payload, ensure_ascii=True)
        return system, user

    @staticmethod
    def _match_element(
        command: str,
        snapshot: ScreenStateSnapshot,
    ) -> dict[str, Any] | None:
        m = re.match(
            r"^(?:double\s+click|right\s+click|click)\s+(.+)$",
            command.strip(),
            flags=re.IGNORECASE,
        )
        if not m:
            return None
        query = m.group(1).strip().strip("\"'").lower()
        if not query:
            return None
        # Pass 1: exact label match
        for el in snapshot.ui_elements:
            label = str(el.get("label") or "").strip().lower()
            if label == query:
                return el
        # Pass 2: substring match (elements are already sorted nearest to gaze)
        for el in snapshot.ui_elements:
            label = str(el.get("label") or "").strip().lower()
            if label and (query in label or label in query):
                return el
        return None

    def _build_proposal(
        self,
        *,
        summary: str,
        command: str,
        mode: str,
        snapshot: ScreenStateSnapshot,
        rationale: str = "",
        matched_el: dict[str, Any] | None = None,
    ) -> SilentProposal:
        el = matched_el if matched_el is not None else self._match_element(command, snapshot)
        target_xy: tuple[int, int] | None = None
        target_size: tuple[int, int] | None = None
        dom_id: int | None = None
        node_id = ""
        if el is not None:
            tx = el.get("x")
            ty = el.get("y")
            if tx is not None and ty is not None:
                target_xy = (int(round(float(tx))), int(round(float(ty))))
            tw = el.get("w")
            th = el.get("h")
            if tw is not None and th is not None and int(tw) > 0 and int(th) > 0:
                target_size = (int(tw), int(th))
            if el.get("dom_id") is not None:
                dom_id = int(el["dom_id"])
            node_id = str(el.get("node_id") or "")
        return SilentProposal(
            summary=summary,
            command=command,
            mode=mode,
            rationale=rationale,
            created_at_s=self._clock(),
            gaze_xy=snapshot.gaze_xy,
            target_xy=target_xy,
            target_size=target_size,
            dom_id=dom_id,
            node_id=node_id,
            destructive=is_destructive_action(command, summary),
        )

    def _query_model_candidates(
        self,
        snapshot: ScreenStateSnapshot,
        mode: str,
    ) -> list[SilentProposal]:
        system, user = self._build_prompts(snapshot, mode)
        raw: str | None = None

        if (
            snapshot.screenshot_jpeg
            and self.vlm_provider is not None
            and getattr(getattr(self.vlm_provider, "capabilities", None), "image_input", False)
            and self._provider_is_ready(self.vlm_provider)
        ):
            try:
                raw = self.vlm_provider.complete(
                    system,
                    user,
                    json=True,
                    images=[snapshot.screenshot_jpeg],
                )
            except Exception as exc:
                self._mark_provider_unready(self.vlm_provider)
                logger.debug("Silent VLM proposal failed (%s); falling back to text LLM.", exc)

        if raw is None and self.llm_agent is not None:
            inner_provider = getattr(self.llm_agent, "provider", None)
            if inner_provider is None or self._provider_is_ready(inner_provider):
                try:
                    raw = self.llm_agent.complete(system, user, json_mode=True)
                except Exception as exc:
                    self._mark_provider_unready(inner_provider)
                    logger.debug("Silent text LLM proposal failed (%s); using deterministic fallback.", exc)

        if not raw:
            return []

        try:
            parsed = json.loads(_strip_json_fences(raw))
        except (ValueError, TypeError):
            return []

        raw_items: list[dict[str, Any]] = []
        if isinstance(parsed, dict) and isinstance(parsed.get("proposals"), list):
            raw_items = [item for item in parsed["proposals"] if isinstance(item, dict)]
        elif isinstance(parsed, dict) and parsed.get("command"):
            raw_items = [parsed]

        rejected = {r.lower() for r in self.rejected_commands}
        seen: set[str] = set()
        out: list[SilentProposal] = []
        for item in raw_items:
            command = " ".join(str(item.get("command") or "").split()).strip()
            summary = " ".join(str(item.get("summary") or "").split()).strip()
            rationale = " ".join(str(item.get("rationale") or "").split()).strip()
            if not command:
                continue
            key = command.lower()
            if key in rejected or key in seen:
                continue
            seen.add(key)
            if not summary:
                summary = command.capitalize()
            out.append(
                self._build_proposal(
                    summary=summary,
                    command=command,
                    mode=mode,
                    snapshot=snapshot,
                    rationale=rationale,
                )
            )
            if len(out) >= 3:
                break
        return out

    def _deterministic_candidates(
        self,
        snapshot: ScreenStateSnapshot,
        mode: str,
        *,
        limit: int = 5,
    ) -> list[SilentProposal]:
        rejected = {r.lower() for r in self.rejected_commands}
        seen: set[str] = set()
        out: list[SilentProposal] = []

        def _add(
            summary: str,
            cmd: str,
            *,
            matched_el: dict[str, Any] | None = None,
        ) -> None:
            key = cmd.lower()
            if key in rejected or key in seen:
                return
            seen.add(key)
            out.append(
                self._build_proposal(
                    summary=summary,
                    command=cmd,
                    mode=mode,
                    snapshot=snapshot,
                    matched_el=matched_el,
                )
            )

        if mode == "navigate":
            for tab_title in snapshot.open_tabs:
                if tab_title and tab_title != snapshot.browser_title:
                    _add(f"Switch to {tab_title[:34]}", f"go to tab {tab_title}")
                    if len(out) >= limit:
                        return out
            for summary, cmd in _NAV_FALLBACK_SEQUENCE:
                _add(summary, cmd)
                if len(out) >= limit:
                    return out
            if not out:
                _add("Scroll down", "scroll down")
            return out

        for el in snapshot.ui_elements:
            label = str(el.get("label") or "").strip()
            if not label:
                continue
            _add(f"Click '{label[:38]}'", f"click {label}", matched_el=el)
            if len(out) >= limit:
                return out

        _add("Click at current gaze", "click")
        _add("Scroll down", "scroll down")
        _add("Next tab", "next tab")
        return out[:limit]

    def _execute_proposal(self, proposal: SilentProposal) -> tuple[str, str]:
        """Execute a confirmed proposal using locked DOM/AT-SPI/coordinate targets first."""
        low = proposal.command.strip().lower()
        is_click_cmd = low.startswith(("click ", "double click ", "right click "))
        is_left_click = low.startswith("click ")
        pointer = getattr(self.router, "pointer", None)
        on_before = getattr(self.router, "on_before_click", None)

        # 1. Locked Firefox DOM element (pixel-perfect, unaffected by post-blink gaze drift)
        if (
            is_click_cmd
            and proposal.dom_id is not None
            and self.firefox_bridge is not None
            and getattr(self.firefox_bridge, "is_connected", False)
        ):
            dom_action = (
                "double_click"
                if low.startswith("double click ")
                else ("right_click" if low.startswith("right click ") else "click")
            )
            try:
                hit = self.firefox_bridge.execute_dom_action(proposal.dom_id, action=dom_action)
                if hit is not None:
                    hx, hy = int(hit[0]), int(hit[1])
                    if callable(on_before):
                        on_before(hx, hy)
                    if pointer is not None:
                        pointer.move_absolute(hx, hy)
                    return ("silent_dom_click", f"Clicked DOM element at ({hx}, {hy})")
            except Exception as exc:
                logger.debug("Locked DOM execution failed (%s); falling back.", exc)

        # 2. Locked Desktop AT-SPI node invoke
        if is_left_click and proposal.node_id and self.desktop_atspi is not None:
            invoke = getattr(self.desktop_atspi, "_invoke", None)
            if callable(invoke):
                try:
                    if invoke(proposal.node_id, action="click"):
                        if proposal.target_xy is not None:
                            tx, ty = proposal.target_xy
                            if callable(on_before):
                                on_before(tx, ty)
                            if pointer is not None:
                                pointer.move_absolute(tx, ty)
                        return ("silent_atspi_click", f"Invoked {proposal.summary}")
                except Exception as exc:
                    logger.debug("Locked AT-SPI invoke failed (%s); falling back.", exc)

        # 3. Locked screen coordinates (immune to gaze moving down to read the HUD)
        if is_click_cmd and proposal.target_xy is not None and pointer is not None:
            tx, ty = proposal.target_xy
            if callable(on_before):
                on_before(tx, ty)
            pointer.move_absolute(tx, ty)
            if low.startswith("double click "):
                pointer.double_click(0x110)
                return ("silent_target_click", f"Double-clicked at ({tx}, {ty})")
            if low.startswith("right click "):
                pointer.click(0x111)
                return ("silent_target_click", f"Right-clicked at ({tx}, {ty})")
            pointer.click(0x110)
            return ("silent_target_click", f"Clicked at ({tx}, {ty})")

        # 4. General command dispatch through VoiceCommandRouter (scroll, tabs, windows, type, keys, media)
        res = self.router.dispatch(proposal.command)
        route = str(getattr(res, "route", "ok"))
        detail = str(getattr(res, "detail", proposal.summary))
        return (route, detail)

    def _activate_next_queued(self) -> SilentProposal | None:
        """Pop and display the next pre-ranked candidate in <1ms (zero LLM wait)."""
        rejected = {r.lower() for r in self.rejected_commands}
        while self.candidate_queue:
            nxt = self.candidate_queue.popleft()
            if nxt.command.lower() in rejected:
                continue
            refreshed = SilentProposal(
                summary=nxt.summary,
                command=nxt.command,
                mode=nxt.mode,
                rationale=nxt.rationale,
                created_at_s=self._clock(),
                gaze_xy=nxt.gaze_xy,
                target_xy=nxt.target_xy,
                target_size=nxt.target_size,
                dom_id=nxt.dom_id,
                node_id=nxt.node_id,
                destructive=nxt.destructive,
            )
            self.current_proposal = refreshed
            self._clear_confirm()
            self._publish_proposal(refreshed, confirm=False)
            return refreshed
        return None

    def propose(
        self,
        mode: str = "act",
        *,
        reset_rejections: bool = False,
        status_hint: str | None = None,
    ) -> SilentProposal:
        """Read current screen/state, rank candidates, and publish the top proposal."""
        if reset_rejections:
            self.rejected_commands.clear()
        self.candidate_queue.clear()
        self._clear_confirm()
        self.mode = mode

        if status_hint:
            self._publish(
                status_hint,
                meta={
                    "mode": "busy",
                    "primary": status_hint,
                    "alternatives": [],
                    "context": self._last_context_label,
                    "hint": _BLINK_HINT,
                    "persistent": True,
                },
            )

        want_screenshot = bool(
            self.vlm_provider is not None
            and getattr(getattr(self.vlm_provider, "capabilities", None), "image_input", False)
            and self._provider_is_ready(self.vlm_provider)
        )
        try:
            snapshot = self.state_reader(include_screenshot=want_screenshot)
        except TypeError:
            snapshot = self.state_reader()

        self._last_context_label = self._context_label(snapshot)

        llm_cands = self._query_model_candidates(snapshot, mode)
        det_cands = self._deterministic_candidates(snapshot, mode, limit=5)

        merged: list[SilentProposal] = []
        seen: set[str] = set()
        for cand in (*llm_cands, *det_cands):
            key = cand.command.lower()
            if key in seen:
                continue
            seen.add(key)
            merged.append(cand)
            if len(merged) >= 5:
                break

        if not merged:
            merged.append(
                self._build_proposal(
                    summary="Scroll down",
                    command="scroll down",
                    mode=mode,
                    snapshot=snapshot,
                )
            )

        primary = merged[0]
        self.candidate_queue.extend(merged[1:])
        self.current_proposal = primary
        self._publish_proposal(primary, confirm=False)
        return primary

    def handle_dwell(self, gaze_xy: tuple[float, float]) -> SilentActionOutcome:
        """Refresh the action proposal when gaze settles on a genuinely new area."""
        if self._is_confirm_armed():
            return SilentActionOutcome(kind="noop", detail="Skipped dwell while destructive confirm is armed.")
        if self.mode == "navigate" and self._is_proposal_fresh():
            return SilentActionOutcome(kind="noop", detail="Skipped dwell during active navigation proposal.")
        if self.current_proposal is not None and self._is_proposal_fresh():
            anchor = self.current_proposal.target_xy or self.current_proposal.gaze_xy
            if anchor is not None:
                dist = math.hypot(gaze_xy[0] - float(anchor[0]), gaze_xy[1] - float(anchor[1]))
                if dist < self.dwell_replace_distance_px:
                    return SilentActionOutcome(
                        kind="noop",
                        detail="Kept active proposal (gaze remained near current target).",
                    )
        proposal = self.propose(mode="act", reset_rejections=True)
        return SilentActionOutcome(
            kind="proposed",
            detail=f"Dwell proposed '{proposal.summary}' at ({gaze_xy[0]:.0f}, {gaze_xy[1]:.0f})",
            proposal=proposal,
        )

    def handle_blink(self, event: BlinkEvent) -> SilentActionOutcome:
        """Process a classified YES / RECONSIDER / NAVIGATE / SCROLL gesture."""
        if event.gesture is BlinkGesture.YES:
            if not self._is_proposal_fresh() or self.current_proposal is None:
                proposal = self.propose(
                    mode="act",
                    reset_rejections=True,
                    status_hint="Reading screen near gaze...",
                )
                return SilentActionOutcome(
                    kind="proposed",
                    detail=f"Prepared proposal (long blink again to run): {proposal.summary}",
                    proposal=proposal,
                )

            proposal = self.current_proposal

            # Two-step guard for destructive / irreversible actions ("no mistakes")
            if proposal.destructive and not self._is_confirm_armed():
                self._pending_confirm_until = self._clock() + self.confirm_ttl_s
                self._publish_proposal(proposal, confirm=True)
                return SilentActionOutcome(
                    kind="confirm",
                    detail=f"Confirm destructive action (long blink again): {proposal.summary}",
                    proposal=proposal,
                )

            self.current_proposal = None
            self.candidate_queue.clear()
            self._clear_confirm()
            self._publish(
                f"Running: {proposal.summary}...",
                meta={
                    "mode": "busy",
                    "primary": f"Running: {proposal.summary}",
                    "alternatives": [],
                    "context": self._last_context_label,
                    "hint": _BLINK_HINT,
                    "persistent": True,
                },
            )
            try:
                route, detail = self._execute_proposal(proposal)
            except Exception as exc:
                self._publish(
                    f"Error running '{proposal.summary}': {exc}",
                    meta={
                        "mode": "error",
                        "primary": f"Could not run: {proposal.summary}",
                        "alternatives": [],
                        "context": str(exc)[:70],
                        "hint": _BLINK_HINT,
                        "persistent": False,
                    },
                )
                return SilentActionOutcome(
                    kind="error",
                    detail=f"Dispatch failed for {proposal.command!r}: {exc}",
                    proposal=proposal,
                )

            self.recent_actions.append(f"{proposal.command} -> {route}")
            self.rejected_commands.clear()
            if self.on_action_executed is not None:
                try:
                    self.on_action_executed(proposal, route, detail)
                except Exception:
                    pass
            self._publish(
                f"Done: {proposal.summary} ({detail})",
                meta={
                    "mode": "done",
                    "primary": f"Done: {proposal.summary}",
                    "alternatives": [],
                    "context": detail[:60],
                    "hint": _BLINK_HINT,
                    "persistent": False,
                },
            )
            return SilentActionOutcome(
                kind="executed",
                detail=detail,
                proposal=proposal,
                dispatch_route=route,
            )

        if event.gesture is BlinkGesture.RECONSIDER:
            was_confirm = self._is_confirm_armed()
            self._clear_confirm()
            if self.current_proposal is not None:
                self.rejected_commands.append(self.current_proposal.command)
            # Instant 0ms step through pre-ranked queue before calling LLM again
            nxt = self._activate_next_queued()
            if nxt is not None:
                verb = "Cancelled confirm ->" if was_confirm else "Next option ->"
                return SilentActionOutcome(
                    kind="reconsidered",
                    detail=f"{verb} {nxt.summary} ({nxt.command})",
                    proposal=nxt,
                )
            proposal = self.propose(
                mode=self.mode,
                reset_rejections=False,
                status_hint="Finding more options...",
            )
            return SilentActionOutcome(
                kind="reconsidered",
                detail=f"Reconsidered -> {proposal.summary} ({proposal.command})",
                proposal=proposal,
            )

        if event.gesture is BlinkGesture.NAVIGATE:
            self._clear_confirm()
            already_nav = self.mode == "navigate" and self._is_proposal_fresh()
            if already_nav:
                if self.current_proposal is not None:
                    self.rejected_commands.append(self.current_proposal.command)
                nxt = self._activate_next_queued()
                if nxt is not None:
                    return SilentActionOutcome(
                        kind="navigate",
                        detail=f"Navigate -> {nxt.summary} ({nxt.command})",
                        proposal=nxt,
                    )
            proposal = self.propose(
                mode="navigate",
                reset_rejections=not already_nav,
                status_hint="Checking navigation options...",
            )
            return SilentActionOutcome(
                kind="navigate",
                detail=f"Navigate -> {proposal.summary} ({proposal.command})",
                proposal=proposal,
            )

        if event.gesture in (BlinkGesture.SCROLL_UP, BlinkGesture.SCROLL_DOWN):
            cmd = "scroll up" if event.gesture is BlinkGesture.SCROLL_UP else "scroll down"
            label = "Scroll up" if event.gesture is BlinkGesture.SCROLL_UP else "Scroll down"
            self.current_proposal = None
            self.candidate_queue.clear()
            self._clear_confirm()
            try:
                res = self.router.dispatch(cmd)
            except Exception as exc:
                self._publish(
                    f"Error running '{label}': {exc}",
                    meta={
                        "mode": "error",
                        "primary": f"Could not {label.lower()}",
                        "alternatives": [],
                        "context": str(exc)[:70],
                        "hint": _BLINK_HINT,
                        "persistent": False,
                    },
                )
                return SilentActionOutcome(
                    kind="error",
                    detail=f"Dispatch failed for {cmd!r}: {exc}",
                )
            route = str(getattr(res, "route", "scroll"))
            detail = str(getattr(res, "detail", label))
            self.recent_actions.append(f"{cmd} -> {route}")
            self.rejected_commands.clear()
            if self.on_action_executed is not None:
                try:
                    self.on_action_executed(
                        SilentProposal(
                            summary=label,
                            command=cmd,
                            mode="navigate",
                            created_at_s=self._clock(),
                        ),
                        route,
                        detail,
                    )
                except Exception:
                    pass
            self._publish(
                f"{label} | {_BLINK_HINT}",
                meta={
                    "mode": "done",
                    "primary": label,
                    "alternatives": [],
                    "context": self._last_context_label,
                    "hint": _BLINK_HINT,
                    "persistent": False,
                },
            )
            return SilentActionOutcome(
                kind="executed",
                detail=detail,
                dispatch_route=route,
            )

        return SilentActionOutcome(kind="noop", detail="Ignored gesture event.")


__all__ = [
    "ScreenStateSnapshot",
    "SilentActionOutcome",
    "SilentBlinkAssistant",
    "SilentProposal",
    "collect_screen_state",
    "is_destructive_action",
]
