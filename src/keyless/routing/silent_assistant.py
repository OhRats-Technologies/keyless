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
    ("Next window", "next window"),
    ("Go back", "back"),
)

_BLINK_HINT = "Long blink: Yes | Head L: Reconsider | Head R: Navigate | Head U/D: Scroll"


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

    kind: str  # "proposed" | "executed" | "reconsidered" | "navigate" | "noop" | "error"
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
    cx = el.get("x")
    cy = el.get("y")
    if cx is None or cy is None:
        return 1e9
    return math.hypot(float(cx) - gaze_xy[0], float(cy) - gaze_xy[1])


def collect_screen_state(
    *,
    gaze_xy: tuple[float, float] | None = None,
    desktop_atspi: Any | None = None,
    firefox_bridge: Any | None = None,
    vlm_clicker: Any | None = None,
    include_screenshot: bool = False,
    allow_ocr_fallback: bool = True,
    max_elements: int = 20,
) -> ScreenStateSnapshot:
    """Gather active window, browser DOM/tabs, AT-SPI nodes, and optional foveated screen crop.

    Skips expensive screenshot/OCR capture when fast AT-SPI/DOM elements are already available
    and no screenshot is requested, keeping proposal latency snappy.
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
            nodes = desktop_atspi.scan_active_window(max_nodes=80)
            for node in nodes or ():
                label = str(getattr(node, "name", "") or "").strip()
                if not label:
                    continue
                role = str(getattr(node, "role", "") or "").strip()
                cx = getattr(node, "center_x", None)
                cy = getattr(node, "center_y", None)
                if cx is None and hasattr(node, "x") and hasattr(node, "width"):
                    cx = int(node.x + node.width * 0.5)
                    cy = int(node.y + node.height * 0.5)
                elements.append(
                    {
                        "source": "desktop",
                        "label": label[:80],
                        "role": role,
                        "x": cx,
                        "y": cy,
                    }
                )
        except Exception as exc:
            logger.debug("AT-SPI scan failed: %s", exc)

    if firefox_bridge is not None and getattr(firefox_bridge, "is_connected", False):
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
        try:
            gx, gy = gaze_xy if gaze_xy is not None else (0.0, 0.0)
            dom_items = firefox_bridge.get_dom_candidates(gx, gy)
            for cand in dom_items or ():
                label = str(
                    getattr(cand, "primary_label", "")
                    or getattr(cand, "text", "")
                    or getattr(cand, "label", "")
                    or ""
                ).strip()
                if not label:
                    continue
                role = str(getattr(cand, "role", "") or getattr(cand, "tag", "") or "link").strip()
                elements.append(
                    {
                        "source": "browser",
                        "label": label[:80],
                        "role": role,
                        "x": getattr(cand, "screen_x", getattr(cand, "global_x", getattr(cand, "x", None))),
                        "y": getattr(cand, "screen_y", getattr(cand, "global_y", getattr(cand, "y", None))),
                    }
                )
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
                elements.append(
                    {
                        "source": "ocr",
                        "label": label[:80],
                        "role": str(getattr(box, "kind", "ui") or "ui"),
                        "x": cx,
                        "y": cy,
                    }
                )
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

    # Deduplicate by normalized label and sort nearest to current gaze
    deduped: list[dict[str, Any]] = []
    seen_labels: set[str] = set()
    for el in sorted(elements, key=lambda item: _element_distance(item, gaze_xy)):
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
    """Propose -> Blink/Head -> Act controller for hands-free, speech-free computer use."""

    def __init__(
        self,
        *,
        router: Any,
        state_reader: Callable[..., ScreenStateSnapshot],
        llm_agent: Any | None = None,
        vlm_provider: Any | None = None,
        on_display: Callable[[str, str], None] | None = None,
        on_action_executed: Callable[[SilentProposal, str, str], None] | None = None,
        proposal_ttl_s: float = 25.0,
        provider_check_ttl_s: float = 25.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.router = router
        self.state_reader = state_reader
        self.llm_agent = llm_agent
        self.vlm_provider = vlm_provider
        self.on_display = on_display
        self.on_action_executed = on_action_executed
        self.proposal_ttl_s = float(proposal_ttl_s)
        self._provider_check_ttl_s = float(provider_check_ttl_s)
        self._clock = clock

        self.current_proposal: SilentProposal | None = None
        self.mode: str = "act"
        self.recent_actions: deque[str] = deque(maxlen=6)
        self.rejected_commands: list[str] = []
        self._provider_ready_cache: dict[int, tuple[float, bool]] = {}

    def _publish(self, text: str) -> None:
        if self.on_display is not None:
            self.on_display(text, "silent_blink")

    def announce_ready(self) -> None:
        """Show an immediate on-screen banner when Silent Mode starts."""
        self._publish(f"Silent mode active | {_BLINK_HINT}")

    def _format_proposal(self, proposal: SilentProposal) -> str:
        prefix = "Navigate" if proposal.mode == "navigate" else "Proposed"
        return f"{prefix}: {proposal.summary} | {_BLINK_HINT}"

    def _is_proposal_fresh(self) -> bool:
        if self.current_proposal is None:
            return False
        return (self._clock() - self.current_proposal.created_at_s) <= self.proposal_ttl_s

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
            "The user explicitly requested NAVIGATION mode. Prefer navigation actions: "
            "`scroll down`, `scroll up`, `next tab`, `previous tab`, `go to tab <name>`, "
            "`new tab`, `back`, `forward`, `next window`, `previous window`, `focus <app>`, "
            "or clicking a clear navigation link/menu near gaze."
            if mode == "navigate"
            else "Propose the single most helpful next action at or near the user's gaze "
            "(clicking a button/link, submitting/confirming, playing/pausing media, "
            "replying/typing into a focused input, or scrolling if reading)."
        )
        system = (
            "You are Keyless Silent Mode, an accessibility assistant for a user in public "
            "who cannot speak and controls their computer with eye gaze, long blinks, and subtle head angles.\n"
            "Inspect the screen state, active window, open tabs, nearby UI elements, and recent actions.\n"
            f"{mode_guidance}\n"
            "Return ONLY valid JSON with keys:\n"
            '- "summary": concise human-readable action (3 to 9 words) shown on screen\n'
            '- "command": a single Keyless router command string chosen from:\n'
            '  "click <label>", "click", "double click <label>", "right click <label>", '
            '"type <text>", "type <text> in <field>", "scroll down", "scroll up", '
            '"scroll to top", "scroll to bottom", "next tab", "previous tab", '
            '"go to tab <name>", "new tab", "close tab", "back", "forward", '
            '"focus <app>", "next window", "previous window", "enter", '
            '"escape", "tab", "space", "play", "pause"\n'
            '- "rationale": brief 1-line reason.\n'
            "CRITICAL: Never repeat any command listed in `rejected_commands`. "
            "Never suggest destructive actions (deleting files, closing unsaved work, sending payments) "
            "unless the user is explicitly staring directly at that control."
        )
        state_payload = {
            "mode": mode,
            "active_app": snapshot.active_app,
            "window_title": snapshot.window_title,
            "gaze_xy": list(snapshot.gaze_xy) if snapshot.gaze_xy is not None else None,
            "browser_url": snapshot.browser_url,
            "browser_title": snapshot.browser_title,
            "open_tabs": list(snapshot.open_tabs),
            "nearby_ui_elements": list(snapshot.ui_elements),
            "recent_actions": list(self.recent_actions),
            "rejected_commands": list(self.rejected_commands),
        }
        user = "Current desktop state:\n" + json.dumps(state_payload, ensure_ascii=True)
        return system, user

    def _query_model(self, snapshot: ScreenStateSnapshot, mode: str) -> SilentProposal | None:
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
            return None

        try:
            parsed = json.loads(_strip_json_fences(raw))
        except (ValueError, TypeError):
            return None

        command = " ".join(str(parsed.get("command") or "").split()).strip()
        summary = " ".join(str(parsed.get("summary") or "").split()).strip()
        rationale = " ".join(str(parsed.get("rationale") or "").split()).strip()
        if not command:
            return None
        if command.lower() in {r.lower() for r in self.rejected_commands}:
            return None
        if not summary:
            summary = command.capitalize()
        target_xy = self._match_element_xy(command, snapshot)
        return SilentProposal(
            summary=summary,
            command=command,
            mode=mode,
            rationale=rationale,
            created_at_s=self._clock(),
            gaze_xy=snapshot.gaze_xy,
            target_xy=target_xy,
        )

    def _deterministic_fallback(
        self,
        snapshot: ScreenStateSnapshot,
        mode: str,
    ) -> SilentProposal:
        rejected = {r.lower() for r in self.rejected_commands}

        if mode == "navigate":
            for tab_title in snapshot.open_tabs:
                if tab_title and tab_title != snapshot.browser_title:
                    cmd = f"go to tab {tab_title}"
                    if cmd.lower() not in rejected:
                        return SilentProposal(
                            summary=f"Switch to tab {tab_title[:36]}",
                            command=cmd,
                            mode="navigate",
                            created_at_s=self._clock(),
                            gaze_xy=snapshot.gaze_xy,
                        )
            for summary, cmd in _NAV_FALLBACK_SEQUENCE:
                if cmd.lower() not in rejected:
                    return SilentProposal(
                        summary=summary,
                        command=cmd,
                        mode="navigate",
                        created_at_s=self._clock(),
                        gaze_xy=snapshot.gaze_xy,
                    )
            return SilentProposal(
                summary="Scroll down",
                command="scroll down",
                mode="navigate",
                created_at_s=self._clock(),
                gaze_xy=snapshot.gaze_xy,
            )

        for el in snapshot.ui_elements:
            label = str(el.get("label") or "").strip()
            if not label:
                continue
            cmd = f"click {label}"
            if cmd.lower() not in rejected:
                tx = el.get("x")
                ty = el.get("y")
                target_xy = (int(round(float(tx))), int(round(float(ty)))) if (tx is not None and ty is not None) else None
                return SilentProposal(
                    summary=f"Click '{label[:40]}'",
                    command=cmd,
                    mode="act",
                    created_at_s=self._clock(),
                    gaze_xy=snapshot.gaze_xy,
                    target_xy=target_xy,
                )

        if "click" not in rejected:
            return SilentProposal(
                summary="Click at current gaze",
                command="click",
                mode="act",
                created_at_s=self._clock(),
                gaze_xy=snapshot.gaze_xy,
            )
        return SilentProposal(
            summary="Scroll down",
            command="scroll down",
            mode="act",
            created_at_s=self._clock(),
            gaze_xy=snapshot.gaze_xy,
        )

    @staticmethod
    def _match_element_xy(
        command: str,
        snapshot: ScreenStateSnapshot,
    ) -> tuple[int, int] | None:
        m = re.match(r"^(?:double\s+click|right\s+click|click)\s+(.+)$", command.strip(), flags=re.IGNORECASE)
        if not m:
            return None
        query = m.group(1).strip().strip("\"'").lower()
        if not query:
            return None
        for el in snapshot.ui_elements:
            label = str(el.get("label") or "").strip().lower()
            if not label:
                continue
            if label == query or query in label or label in query:
                tx = el.get("x")
                ty = el.get("y")
                if tx is not None and ty is not None:
                    return (int(round(float(tx))), int(round(float(ty))))
        return None

    def _fallback_click_target(self, proposal: SilentProposal) -> tuple[str, str] | None:
        """If named click missed after gaze moved during the long blink, click the saved target_xy."""
        if proposal.target_xy is None:
            return None
        low = proposal.command.strip().lower()
        if not low.startswith(("click ", "double click ", "right click ")):
            return None
        pointer = getattr(self.router, "pointer", None)
        if pointer is None:
            return None
        tx, ty = proposal.target_xy
        on_before = getattr(self.router, "on_before_click", None)
        if callable(on_before):
            on_before(tx, ty)
        pointer.move_absolute(tx, ty)
        if low.startswith("double click "):
            pointer.double_click(0x110)  # BTN_LEFT
            return ("silent_target_click", f"Double-clicked saved target at ({tx}, {ty})")
        if low.startswith("right click "):
            pointer.click(0x111)  # BTN_RIGHT
            return ("silent_target_click", f"Right-clicked saved target at ({tx}, {ty})")
        pointer.click(0x110)  # BTN_LEFT
        return ("silent_target_click", f"Clicked saved target at ({tx}, {ty})")

    def propose(
        self,
        mode: str = "act",
        *,
        reset_rejections: bool = False,
        status_hint: str | None = None,
    ) -> SilentProposal:
        """Read current screen/state and publish a new action proposal."""
        if reset_rejections:
            self.rejected_commands.clear()
        self.mode = mode
        if status_hint:
            self._publish(status_hint)
        want_screenshot = bool(
            self.vlm_provider is not None
            and getattr(getattr(self.vlm_provider, "capabilities", None), "image_input", False)
            and self._provider_is_ready(self.vlm_provider)
        )
        try:
            snapshot = self.state_reader(include_screenshot=want_screenshot)
        except TypeError:
            snapshot = self.state_reader()
        proposal = self._query_model(snapshot, mode)
        if proposal is None:
            proposal = self._deterministic_fallback(snapshot, mode)
        self.current_proposal = proposal
        self._publish(self._format_proposal(proposal))
        return proposal

    def handle_dwell(self, gaze_xy: tuple[float, float]) -> SilentActionOutcome:
        """Refresh the action proposal when the user's gaze settles on a new area."""
        # Do not clobber an active navigation cycle with passive gaze dwell
        if self.mode == "navigate" and self._is_proposal_fresh():
            return SilentActionOutcome(kind="noop", detail="Skipped dwell during active navigation proposal.")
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
                # Safe two-step: prepare a proposal with immediate feedback so a second long blink executes
                proposal = self.propose(
                    mode="act",
                    reset_rejections=True,
                    status_hint="Long blink -> Reading screen near gaze...",
                )
                return SilentActionOutcome(
                    kind="proposed",
                    detail=f"Prepared proposal (long blink again to run): {proposal.summary}",
                    proposal=proposal,
                )
            proposal = self.current_proposal
            self.current_proposal = None
            self._publish(f"Running: {proposal.summary}...")
            try:
                res = self.router.dispatch(proposal.command)
            except Exception as exc:
                self._publish(f"Error running '{proposal.summary}': {exc}")
                return SilentActionOutcome(
                    kind="error",
                    detail=f"Dispatch failed for {proposal.command!r}: {exc}",
                    proposal=proposal,
                )
            route = str(getattr(res, "route", "ok"))
            detail = str(getattr(res, "detail", proposal.summary))
            if route in ("gaze_vlm_miss", "unmatched", "error"):
                fb = self._fallback_click_target(proposal)
                if fb is not None:
                    route, detail = fb
            self.recent_actions.append(f"{proposal.command} -> {route}")
            self.rejected_commands.clear()
            if self.on_action_executed is not None:
                try:
                    self.on_action_executed(proposal, route, detail)
                except Exception:
                    pass
            self._publish(f"Done: {proposal.summary} ({detail})")
            return SilentActionOutcome(
                kind="executed",
                detail=detail,
                proposal=proposal,
                dispatch_route=route,
            )

        if event.gesture is BlinkGesture.RECONSIDER:
            if self.current_proposal is not None:
                self.rejected_commands.append(self.current_proposal.command)
            proposal = self.propose(
                mode=self.mode,
                reset_rejections=False,
                status_hint="Head Left -> Reconsidering next option...",
            )
            return SilentActionOutcome(
                kind="reconsidered",
                detail=f"Reconsidered -> {proposal.summary} ({proposal.command})",
                proposal=proposal,
            )

        if event.gesture is BlinkGesture.NAVIGATE:
            already_nav = self.mode == "navigate" and self._is_proposal_fresh()
            if already_nav and self.current_proposal is not None:
                self.rejected_commands.append(self.current_proposal.command)
            proposal = self.propose(
                mode="navigate",
                reset_rejections=not already_nav,
                status_hint="Head Right -> Checking navigation options...",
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
            try:
                res = self.router.dispatch(cmd)
            except Exception as exc:
                self._publish(f"Error running '{label}': {exc}")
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
                        SilentProposal(summary=label, command=cmd, mode="navigate", created_at_s=self._clock()),
                        route,
                        detail,
                    )
                except Exception:
                    pass
            self._publish(f"{label} | {_BLINK_HINT}")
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
]
