"""Pure LLM cross-platform silent assistant controlled by long blinks and head angles.

All deterministic/regex/substring heuristics are removed: every action proposal,
target element selection (`element_id`), and `destructive` safety flag comes
exclusively from the configured LLM/VLM.
"""

from __future__ import annotations

import json
import logging
import math
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from keyless.platform.keys import BUTTON_LEFT, BUTTON_RIGHT
from keyless.routing.silent_screen import (
    ScreenStateSnapshot,
    build_silent_prompts,
    collect_screen_state,
    strip_json_fences,
)
from keyless.vision.blink_gestures import BlinkEvent, BlinkGesture

logger = logging.getLogger(__name__)

_BLINK_HINT = "Long blink: Yes | Head L: Next option | Head R: Navigate | Head U/D: Scroll"
_CONFIRM_HINT = "Long blink again: CONFIRM | Head L: Cancel"


@dataclass(frozen=True)
class SilentProposal:
    """One structured desktop/browser action proposed by the LLM."""

    summary: str
    action: dict[str, Any] = field(default_factory=dict)
    mode: str = "act"
    rationale: str = ""
    created_at_s: float = 0.0
    gaze_xy: tuple[float, float] | None = None
    element_id: int | None = None
    target_xy: tuple[int, int] | None = None
    target_size: tuple[int, int] | None = None
    dom_id: int | None = None
    node_id: str = ""
    destructive: bool = False

    @property
    def command(self) -> str:
        """Compact readable action descriptor for logs/history."""
        intent = str(self.action.get("intent") or "").strip()
        target = str(self.action.get("target") or self.action.get("text") or "").strip()
        return f"{intent} {target}".strip() if target else (intent or self.summary)


@dataclass(frozen=True)
class SilentActionOutcome:
    """Result of handling a blink/head gesture or gaze dwell event."""

    kind: str  # "proposed" | "confirm" | "executed" | "reconsidered" | "navigate" | "noop" | "error"
    detail: str
    proposal: SilentProposal | None = None
    dispatch_route: str = ""


class SilentBlinkAssistant:
    """Propose (LLM) -> Long Blink / Head Angle -> Act controller."""

    def __init__(
        self,
        *,
        router: Any,
        state_reader: Callable[..., ScreenStateSnapshot],
        llm_agent: Any | None = None,
        vlm_provider: Any | None = None,
        pointer: Any | None = None,
        on_before_click: Callable[[int, int], None] | None = None,
        browser_bridge: Any | None = None,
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
        self._pointer = pointer
        self._on_before_click = on_before_click
        self.browser_bridge = browser_bridge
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
        self.rejected_actions: list[str] = []
        self._pending_confirm_until: float = 0.0
        self._last_context_label: str = ""
        self._last_snapshot: ScreenStateSnapshot | None = None
        self._provider_ready_cache: dict[int, tuple[float, bool]] = {}

    def _resolve_pointer(self) -> Any | None:
        if self._pointer is not None:
            return self._pointer
        direct = getattr(self.router, "pointer", None)
        if direct is not None:
            return direct
        executor = getattr(self.router, "_executor", None)
        return getattr(executor, "pointer", None)

    def _resolve_on_before_click(self) -> Callable[[int, int], None] | None:
        if self._on_before_click is not None:
            return self._on_before_click
        fn = getattr(self.router, "on_before_click", None)
        if callable(fn):
            return fn
        executor = getattr(self.router, "_executor", None)
        gaze = getattr(executor, "gaze", None)
        gfn = getattr(gaze, "on_before_click", None)
        return gfn if callable(gfn) else None

    def _publish(self, text: str, meta: dict[str, Any] | None = None) -> None:
        if self.on_display is None:
            return
        try:
            self.on_display(text, "silent_blink", meta or {})
        except TypeError:
            self.on_display(text, "silent_blink")

    def _publish_status(
        self,
        text: str,
        *,
        mode: str,
        primary: str,
        context: str = "",
        hint: str = _BLINK_HINT,
        persistent: bool = False,
    ) -> None:
        self._publish(
            text,
            meta={
                "mode": mode,
                "primary": primary,
                "alternatives": [],
                "context": context,
                "hint": hint,
                "persistent": persistent,
            },
        )

    def announce_ready(self) -> None:
        """Show an immediate on-screen banner when Silent Mode starts."""
        self._publish_status(
            f"Silent mode active | {_BLINK_HINT}",
            mode="ready",
            primary="Silent mode active",
            context="Look at any button or long-blink to start",
            persistent=True,
        )

    @staticmethod
    def _context_label(snapshot: ScreenStateSnapshot) -> str:
        app = snapshot.active_app.strip()
        title = (snapshot.browser_title or snapshot.window_title or "").strip()
        if app and title:
            return f"{app} · {title[:44]}"
        return (title or app)[:50]

    @staticmethod
    def _action_key(action: dict[str, Any], summary: str) -> str:
        intent = str(action.get("intent") or "").strip().lower()
        eid = action.get("element_id")
        target = str(action.get("target") or action.get("text") or action.get("direction") or action.get("key") or "").strip().lower()
        return f"{intent}:{eid}:{target}" if (intent or target) else summary.strip().lower()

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
        return self.current_proposal is not None and (
            self._clock() - self.current_proposal.created_at_s
        ) <= self.proposal_ttl_s

    def _is_confirm_armed(self) -> bool:
        return (
            self.current_proposal is not None
            and self._pending_confirm_until > 0.0
            and self._clock() <= self._pending_confirm_until
        )

    def _clear_confirm(self) -> None:
        self._pending_confirm_until = 0.0

    def _provider_is_ready(self, provider: Any | None) -> bool:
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
            ready = bool(getattr(status_fn(), "ready", True))
        except Exception:
            ready = False
        self._provider_ready_cache[key] = (now, ready)
        return ready

    def _mark_provider_unready(self, provider: Any | None) -> None:
        if provider is not None:
            self._provider_ready_cache[id(provider)] = (self._clock(), False)

    def _build_proposal(
        self,
        *,
        summary: str,
        action: dict[str, Any],
        mode: str,
        snapshot: ScreenStateSnapshot,
        destructive: bool,
        rationale: str = "",
    ) -> SilentProposal:
        raw_eid = action.get("element_id")
        element_id: int | None = None
        if raw_eid is not None and not isinstance(raw_eid, bool):
            try:
                eid = int(raw_eid)
                if 1 <= eid <= len(snapshot.ui_elements):
                    element_id = eid
            except (TypeError, ValueError):
                pass

        target_xy: tuple[int, int] | None = None
        target_size: tuple[int, int] | None = None
        dom_id: int | None = None
        node_id = ""
        if element_id is not None:
            el = snapshot.ui_elements[element_id - 1]
            tx, ty = el.get("x"), el.get("y")
            if tx is not None and ty is not None:
                target_xy = (int(round(float(tx))), int(round(float(ty))))
            tw, th = el.get("w"), el.get("h")
            if tw is not None and th is not None and int(tw) > 0 and int(th) > 0:
                target_size = (int(tw), int(th))
            if el.get("dom_id") is not None:
                dom_id = int(el["dom_id"])
            node_id = str(el.get("node_id") or "")

        return SilentProposal(
            summary=summary,
            action=dict(action),
            mode=mode,
            rationale=rationale,
            created_at_s=self._clock(),
            gaze_xy=snapshot.gaze_xy,
            element_id=element_id,
            target_xy=target_xy,
            target_size=target_size,
            dom_id=dom_id,
            node_id=node_id,
            destructive=bool(destructive),
        )

    def _query_model_candidates(self, snapshot: ScreenStateSnapshot, mode: str) -> list[SilentProposal]:
        system, user = build_silent_prompts(
            snapshot,
            mode,
            recent_actions=list(self.recent_actions),
            rejected_summaries=list(self.rejected_actions),
        )
        raw: str | None = None

        if (
            snapshot.screenshot_jpeg
            and self.vlm_provider is not None
            and getattr(getattr(self.vlm_provider, "capabilities", None), "image_input", False)
            and self._provider_is_ready(self.vlm_provider)
        ):
            try:
                raw = self.vlm_provider.complete(
                    system, user, json=True, images=[snapshot.screenshot_jpeg]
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
                    logger.debug("Silent text LLM proposal failed: %s", exc)

        if not raw:
            return []
        try:
            parsed = json.loads(strip_json_fences(raw))
        except (ValueError, TypeError):
            return []

        raw_items: list[dict[str, Any]] = []
        if isinstance(parsed, dict) and isinstance(parsed.get("proposals"), list):
            raw_items = [item for item in parsed["proposals"] if isinstance(item, dict)]
        elif isinstance(parsed, dict) and isinstance(parsed.get("action"), dict):
            raw_items = [parsed]

        rejected = {r.lower() for r in self.rejected_actions}
        seen: set[str] = set()
        out: list[SilentProposal] = []
        for item in raw_items:
            action = item.get("action")
            if not isinstance(action, dict) or not str(action.get("intent") or "").strip():
                continue
            summary = " ".join(str(item.get("summary") or "").split()).strip()
            rationale = " ".join(str(item.get("rationale") or "").split()).strip()
            destructive = bool(item.get("destructive", False))
            if not summary:
                intent = str(action.get("intent") or "").strip()
                tgt = str(action.get("target") or action.get("text") or "").strip()
                summary = f"{intent.replace('_', ' ').capitalize()} {tgt}".strip()
            key = self._action_key(action, summary)
            if key in rejected or summary.lower() in rejected or key in seen:
                continue
            seen.add(key)
            out.append(
                self._build_proposal(
                    summary=summary,
                    action=action,
                    mode=mode,
                    snapshot=snapshot,
                    destructive=destructive,
                    rationale=rationale,
                )
            )
            if len(out) >= 3:
                break
        return out

    def _execute_proposal(self, proposal: SilentProposal) -> tuple[str, str]:
        """Execute one LLM-proposed structured action without any text heuristics."""
        intent = str(proposal.action.get("intent") or "").strip().lower()
        button = str(proposal.action.get("button") or "left").strip().lower()
        text_to_type = str(proposal.action.get("text") or "")
        is_click = intent == "click_target"
        is_type_into = intent == "type_into"
        pointer = self._resolve_pointer()
        on_before = self._resolve_on_before_click()

        if (
            (is_click or is_type_into)
            and proposal.dom_id is not None
            and self.browser_bridge is not None
            and getattr(self.browser_bridge, "is_connected", False)
            and button != "right"
        ):
            dom_action = (
                "type_into"
                if is_type_into
                else ("double_click" if button == "double" else "click")
            )
            try:
                hit = self.browser_bridge.execute_dom_action(
                    proposal.dom_id, action=dom_action, text=text_to_type
                )
                if hit is not None:
                    hx, hy = int(hit[0]), int(hit[1])
                    if callable(on_before):
                        on_before(hx, hy)
                    if pointer is not None:
                        pointer.move_absolute(hx, hy)
                    return ("silent_dom_click", f"DOM {dom_action} at ({hx}, {hy})")
            except Exception as exc:
                logger.debug("Locked DOM execution failed (%s); falling back.", exc)

        if is_click and button == "left" and proposal.node_id and self.desktop_atspi is not None:
            invoke = getattr(self.desktop_atspi, "invoke", None) or getattr(self.desktop_atspi, "_invoke", None)
            if callable(invoke):
                try:
                    if invoke(proposal.node_id, action="click"):
                        if proposal.target_xy is not None:
                            tx, ty = proposal.target_xy
                            if callable(on_before):
                                on_before(tx, ty)
                            if pointer is not None:
                                pointer.move_absolute(tx, ty)
                        return ("silent_ax_click", f"Invoked {proposal.summary}")
                except Exception as exc:
                    logger.debug("Locked accessibility invoke failed (%s); falling back.", exc)

        if (is_click or is_type_into) and proposal.target_xy is not None and pointer is not None:
            tx, ty = proposal.target_xy
            if callable(on_before):
                on_before(tx, ty)
            pointer.move_absolute(tx, ty)
            if button == "double":
                pointer.double_click(BUTTON_LEFT)
                return ("silent_target_click", f"Double-clicked at ({tx}, {ty})")
            if button == "right":
                pointer.click(BUTTON_RIGHT)
                return ("silent_target_click", f"Right-clicked at ({tx}, {ty})")
            pointer.click(BUTTON_LEFT)
            if is_type_into and text_to_type:
                pointer.type_text(text_to_type)
                return ("silent_target_type", f"Typed into target at ({tx}, {ty})")
            return ("silent_target_click", f"Clicked at ({tx}, {ty})")

        exec_plan = getattr(self.router, "execute_llm_plan", None)
        if callable(exec_plan):
            res = exec_plan(proposal.action, raw=proposal.summary, snapshot=self._last_snapshot)
            return (str(getattr(res, "route", "ok")), str(getattr(res, "detail", proposal.summary)))

        res = self.router.dispatch(proposal.command)
        return (str(getattr(res, "route", "ok")), str(getattr(res, "detail", proposal.summary)))

    def _activate_next_queued(self) -> SilentProposal | None:
        rejected = {r.lower() for r in self.rejected_actions}
        while self.candidate_queue:
            nxt = self.candidate_queue.popleft()
            key = self._action_key(nxt.action, nxt.summary)
            if key in rejected or nxt.summary.lower() in rejected:
                continue
            refreshed = SilentProposal(
                summary=nxt.summary,
                action=nxt.action,
                mode=nxt.mode,
                rationale=nxt.rationale,
                created_at_s=self._clock(),
                gaze_xy=nxt.gaze_xy,
                element_id=nxt.element_id,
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
    ) -> SilentProposal | None:
        """Read current screen/state, query the LLM, and publish its top ranked proposal."""
        if reset_rejections:
            self.rejected_actions.clear()
        self.candidate_queue.clear()
        self._clear_confirm()
        self.mode = mode

        if status_hint:
            self._publish_status(
                status_hint,
                mode="busy",
                primary=status_hint,
                context=self._last_context_label,
                persistent=True,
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

        self._last_snapshot = snapshot
        self._last_context_label = self._context_label(snapshot)
        llm_cands = self._query_model_candidates(snapshot, mode)
        if not llm_cands:
            self.current_proposal = None
            self._publish_status(
                "No LLM proposal available (check your AI provider in Settings)",
                mode="error",
                primary="LLM unavailable",
                context="Configure an AI provider in Settings for Silent Mode",
            )
            return None

        primary = llm_cands[0]
        self.candidate_queue.extend(llm_cands[1:])
        self.current_proposal = primary
        self._publish_proposal(primary, confirm=False)
        return primary

    def handle_dwell(self, gaze_xy: tuple[float, float]) -> SilentActionOutcome:
        """Refresh the LLM proposal when gaze settles on a genuinely new area."""
        if self._is_confirm_armed():
            return SilentActionOutcome(kind="noop", detail="Skipped dwell while destructive confirm is armed.")
        if self.mode == "navigate" and self._is_proposal_fresh():
            return SilentActionOutcome(kind="noop", detail="Skipped dwell during active navigation proposal.")
        if self.current_proposal is not None and self._is_proposal_fresh():
            anchor = self.current_proposal.target_xy or self.current_proposal.gaze_xy
            if anchor is not None:
                if math.hypot(gaze_xy[0] - float(anchor[0]), gaze_xy[1] - float(anchor[1])) < self.dwell_replace_distance_px:
                    return SilentActionOutcome(
                        kind="noop",
                        detail="Kept active proposal (gaze remained near current target).",
                    )
        proposal = self.propose(mode="act", reset_rejections=True)
        if proposal is None:
            return SilentActionOutcome(kind="error", detail="LLM returned no proposal on gaze dwell.")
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
                if proposal is None:
                    return SilentActionOutcome(kind="error", detail="No LLM proposal available.")
                return SilentActionOutcome(
                    kind="proposed",
                    detail=f"Prepared proposal (long blink again to run): {proposal.summary}",
                    proposal=proposal,
                )

            proposal = self.current_proposal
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
            self._publish_status(
                f"Running: {proposal.summary}...",
                mode="busy",
                primary=f"Running: {proposal.summary}",
                context=self._last_context_label,
                persistent=True,
            )
            try:
                route, detail = self._execute_proposal(proposal)
            except Exception as exc:
                self._publish_status(
                    f"Error running '{proposal.summary}': {exc}",
                    mode="error",
                    primary=f"Could not run: {proposal.summary}",
                    context=str(exc)[:70],
                )
                return SilentActionOutcome(
                    kind="error",
                    detail=f"Dispatch failed for {proposal.command!r}: {exc}",
                    proposal=proposal,
                )

            self.recent_actions.append(f"{proposal.summary} -> {route}")
            self.rejected_actions.clear()
            if self.on_action_executed is not None:
                try:
                    self.on_action_executed(proposal, route, detail)
                except Exception:
                    pass
            self._publish_status(
                f"Done: {proposal.summary} ({detail})",
                mode="done",
                primary=f"Done: {proposal.summary}",
                context=detail[:60],
            )
            return SilentActionOutcome(
                kind="executed", detail=detail, proposal=proposal, dispatch_route=route
            )

        if event.gesture is BlinkGesture.RECONSIDER:
            was_confirm = self._is_confirm_armed()
            self._clear_confirm()
            if self.current_proposal is not None:
                self.rejected_actions.append(self.current_proposal.summary)
            nxt = self._activate_next_queued()
            if nxt is not None:
                verb = "Cancelled confirm ->" if was_confirm else "Next option ->"
                return SilentActionOutcome(
                    kind="reconsidered",
                    detail=f"{verb} {nxt.summary} ({nxt.command})",
                    proposal=nxt,
                )
            proposal = self.propose(
                mode=self.mode, reset_rejections=False, status_hint="Asking LLM for more options..."
            )
            if proposal is None:
                return SilentActionOutcome(kind="error", detail="No more LLM options available.")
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
                    self.rejected_actions.append(self.current_proposal.summary)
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
                status_hint="Asking LLM for navigation options...",
            )
            if proposal is None:
                return SilentActionOutcome(kind="error", detail="No LLM navigation options available.")
            return SilentActionOutcome(
                kind="navigate",
                detail=f"Navigate -> {proposal.summary} ({proposal.command})",
                proposal=proposal,
            )

        if event.gesture in (BlinkGesture.SCROLL_UP, BlinkGesture.SCROLL_DOWN):
            direction = "up" if event.gesture is BlinkGesture.SCROLL_UP else "down"
            label = "Scroll up" if direction == "up" else "Scroll down"
            scroll_plan = {"intent": "scroll", "direction": direction, "amount": "normal"}
            self.current_proposal = None
            self.candidate_queue.clear()
            self._clear_confirm()
            try:
                exec_plan = getattr(self.router, "execute_llm_plan", None)
                res = (
                    exec_plan(scroll_plan, raw=label)
                    if callable(exec_plan)
                    else self.router.dispatch(f"scroll {direction}")
                )
            except Exception as exc:
                self._publish_status(
                    f"Error running '{label}': {exc}",
                    mode="error",
                    primary=f"Could not {label.lower()}",
                    context=str(exc)[:70],
                )
                return SilentActionOutcome(kind="error", detail=f"Scroll failed: {exc}")
            route = str(getattr(res, "route", "scroll"))
            detail = str(getattr(res, "detail", label))
            self.recent_actions.append(f"{label} -> {route}")
            self.rejected_actions.clear()
            if self.on_action_executed is not None:
                try:
                    self.on_action_executed(
                        SilentProposal(
                            summary=label,
                            action=scroll_plan,
                            mode="navigate",
                            created_at_s=self._clock(),
                        ),
                        route,
                        detail,
                    )
                except Exception:
                    pass
            self._publish_status(
                f"{label} | {_BLINK_HINT}",
                mode="done",
                primary=label,
                context=self._last_context_label,
            )
            return SilentActionOutcome(kind="executed", detail=detail, dispatch_route=route)

        return SilentActionOutcome(kind="noop", detail="Ignored gesture event.")


__all__ = [
    "ScreenStateSnapshot",
    "SilentActionOutcome",
    "SilentBlinkAssistant",
    "SilentProposal",
    "collect_screen_state",
]
