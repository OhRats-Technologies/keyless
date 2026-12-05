"""Voice-driven, fully autonomous multi-step browser agent with stop and a run log."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import socket
import threading
import time
from urllib.parse import urlparse
from pathlib import Path
from collections.abc import Awaitable, Callable
from typing import Any, Literal

from pydantic import BaseModel, Field

from keyless.browser.agent_prompt import (
    SYSTEM_PROMPT, clean_goal, is_open_goal, page_note, play_query, reflex, site_name,
    wants_fullscreen, wants_new_tab, wants_theater,
)
from keyless.browser import site_check, skills
from keyless.browser.page_tools import youtube_search_url
from keyless.browser.surface import PageObservation
from keyless.browser.surface import BrowserSurface
from keyless.models.reasoning import TOOLS, ToolCall

logger = logging.getLogger(__name__)


class AgentAction(BaseModel):
    """Structured single-step action returned by the browser planner LLM."""

    thought: str = Field(
        default="",
        description="Brief reasoning for the next browser action.",
    )
    tool: Literal[
        "navigate",
        "search_youtube",
        "search_web",
        "search_site",
        "click",
        "type",
        "select_option",
        "set_checked",
        "press_key",
        "scroll",
        "go_back",
        "new_tab",
        "close_tab",
        "switch_tab",
        "inspect_visual",
        "read_skill",
        "harness_feedback",
        "ask_user",
        "done",
    ] = Field(
        description=(
            "Browser tool to invoke. search_web opens Google, unless the text names a site "
            "(e.g. 'youtube cocomelon', 'github keyless'), which searches that site; "
            "search_youtube opens YouTube results; search_site searches inside a named site."
        )
    )
    ref: str = Field(default="", description="Element ref like 'e12' for click/type.")
    url: str = Field(default="", description="Target URL for navigate or new_tab.")
    site: str = Field(default="", description="Site name for search_site, e.g. 'youtube'.")
    text: str = Field(
        default="",
        description="Text to type, or final spoken summary for done.",
    )
    press_enter: bool = Field(default=False, description="Press Enter after typing.")
    direction: str = Field(default="down", description="Scroll direction: up or down.")
    amount: int = Field(default=600, description="Scroll distance in pixels.")
    tab_index: int = Field(default=0, description="0-based tab index for switch_tab.")
    key: str = Field(default="", description="Keyboard key for press_key.")
    checked: bool = Field(
        default=True,
        description="Desired state for a checkbox or switch when using set_checked.",
    )
    feedback_kind: Literal[
        "missing_info", "ambiguous_goal", "page_unreadable", "tool_gap", "other"
    ] = Field(default="other", description="Why the harness feedback was raised.")


PlannerFn = Callable[[str, str, bytes | None], Awaitable[AgentAction]]
SpeakFn = Callable[[str], Any]
StatusFn = Callable[[str, str, list[dict[str, Any]]], Any]

RUN_LOG = Path.home() / "Library" / "Logs" / "Keyless" / "browser_agent.jsonl"
HARNESS_FEEDBACK_LOG = Path.home() / "Library" / "Logs" / "Keyless" / "harness_feedback.jsonl"

_SYSTEM_PROMPT = SYSTEM_PROMPT


_SINGLE_ACTION_GOAL_RE = re.compile(
    r"^(?:(?:uh|um|please|can you|could you|just)\s+)*"
    r"(?:click|press|select|tap|toggle|check|uncheck|choose|pick)\s+",
    re.IGNORECASE,
)
_MULTI_STEP_CONNECTOR_RE = re.compile(r"\b(?:and|then|after|next)\b", re.IGNORECASE)


def _is_single_action_goal(goal: str) -> bool:
    """Return True when the user asked for one direct click/press/toggle action."""
    cleaned = (goal or "").strip(" .,!?\"'")
    if not cleaned or _MULTI_STEP_CONNECTOR_RE.search(cleaned):
        return False
    return bool(_SINGLE_ACTION_GOAL_RE.match(cleaned))


_FAILED_RE = re.compile(r"-> (?:stale_ref|not_found|failed|timeout)")
_ONE_SHOT_TOOLS = ("click", "press_key", "select_option", "set_checked")


async def _unresolvable_host(url: str) -> str:
    """Return the host when DNS says it does not exist (an invented URL); else ''."""
    host = urlparse(url if "//" in url else f"https://{url}").hostname or ""
    if not host:
        return ""
    try:
        await asyncio.get_running_loop().getaddrinfo(host, 443)
    except socket.gaierror as exc:
        return host if exc.errno in (socket.EAI_NONAME, getattr(socket, "EAI_NODATA", -1)) else ""
    except OSError:
        return ""
    return ""


class _GoalRun:
    """Mutable per-goal state: history and repeated-action detection."""

    def __init__(self, goal: str, single_action: bool) -> None:
        self.goal = goal
        self.single_action = single_action
        self.history: list[str] = []
        self.pending_image: bytes | None = None
        self.think_s = 0.0
        self.wants_tab = wants_new_tab(goal)
        self.tab_opened = False
        self.open_goal = is_open_goal(goal)
        self.opened_url = ""
        self.finish_after_first = False
        self.searched = False
        self._recent_sigs: list[tuple[str, str, str]] = []
        self.failed: dict[str, str] = {}
        self.rejections = 0
        self.done_rejections = 0
        self.additions: list[str] = []
        self.play_query = play_query(goal)
        self.theater = wants_theater(goal)
        self.theater_done = False
        self.fullscreen = wants_fullscreen(goal)
        self.fullscreen_done = False
        self.search_counts: dict[str, int] = {}
        self.feedback_count = 0
        self.done: list[str] = []
        self.blocked: list[str] = []
        self.learned: list[str] = []
        self.tried_videos: set[str] = set()
        self.tried_titles: set[str] = set()
        self.latest = bool(re.search(r"\b(?:latest|newest|most recent)\b", goal, re.IGNORECASE))
        self.latest_applied = False
        self.pending_video_ref = ""

    def is_repeating(self, url: str, action: AgentAction) -> bool:
        """True when this action repeats the previous one or the one before it.

        Searches and navigations compare on the target alone: doing the same
        search from a different page is still the same loop.
        """
        target = (action.ref or action.key or action.url or action.text).strip().strip("[]")
        if action.tool in ("search_web", "search_youtube", "navigate", "new_tab"):
            sig = (action.tool, target)
        else:
            sig = (url, action.tool, target)
        repeating = bool(
            self._recent_sigs
            and (
                self._recent_sigs[-1] == sig
                or (len(self._recent_sigs) >= 2 and self._recent_sigs[-2] == sig)
            )
        )
        self._recent_sigs.append(sig)
        return repeating


class VoiceBrowserAgent:
    """Executes multi-step voice goals against a BrowserSurface, autonomously."""

    def __init__(
        self,
        session: BrowserSurface,
        planner: PlannerFn,
        speak: SpeakFn | None = None,
        max_steps: int = 10,
        on_status: StatusFn | None = None,
        run_log: Path | None = RUN_LOG,
        feedback_log: Path | None = HARNESS_FEEDBACK_LOG,
    ) -> None:
        self.session = session
        self.planner = planner
        self.speak = speak
        self.max_steps = max_steps
        self.on_status = on_status
        self.run_log = run_log
        self.feedback_log = feedback_log

        self._running = False
        self._cancelled = False
        self._steps: list[dict[str, Any]] = []
        self._steer_lock = threading.Lock()
        self._pending_steers: list[str] = []

    @property
    def is_running(self) -> bool:
        return self._running

    def _say(self, message: str) -> None:
        text = (message or "").strip()
        if not text or self.speak is None:
            return
        try:
            self.speak(text)
        except Exception as exc:
            logger.debug("Browser agent speak() failed: %s", exc)

    def cancel(self) -> None:
        """Stop between actions. Idempotent: a no-op when nothing is running."""
        if self._running:
            self._cancelled = True

    def steer(self, instruction: str) -> bool:
        """Add a follow-up instruction to the running goal; False when idle."""
        text = (instruction or "").strip()
        if not text or not self._running:
            return False
        with self._steer_lock:
            self._pending_steers.append(text)
        return True

    def _take_steers(self) -> list[str]:
        with self._steer_lock:
            taken = self._pending_steers[:]
            self._pending_steers.clear()
        return taken

    def _publish(self, state: str, goal: str) -> None:
        if self.on_status is None:
            return
        try:
            self.on_status(state, goal, list(self._steps[-8:]))
        except Exception as exc:
            logger.debug("Browser agent status hook failed: %s", exc)

    def _log(self, goal: str, entry: dict[str, Any]) -> None:
        if self.run_log is None:
            return
        try:
            self.run_log.parent.mkdir(parents=True, exist_ok=True)
            with self.run_log.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"t": time.time(), "goal": goal, **entry}) + "\n")
        except OSError as exc:
            logger.debug("Browser agent run log failed: %s", exc)

    def _log_feedback(self, goal: str, step: int, action: AgentAction, obs: PageObservation) -> None:
        if self.feedback_log is None:
            return
        try:
            self.feedback_log.parent.mkdir(parents=True, exist_ok=True)
            with self.feedback_log.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps({
                    "t": time.time(),
                    "goal": goal,
                    "step": step,
                    "kind": action.feedback_kind,
                    "text": action.text,
                    "url": obs.url,
                    "model": str(getattr(self.planner, "model_name", "")),
                }) + "\n")
        except OSError as exc:
            logger.debug("Harness feedback log failed: %s", exc)

    @staticmethod
    def _build_user_prompt(
        goal: str,
        obs: PageObservation,
        history: list[str],
        step: int,
        max_steps: int,
        note: str = "",
    ) -> str:
        hist_block = "\n".join(f"  {h}" for h in history[-6:]) if history else "  (none yet)"
        return (
            f"User Goal: {goal}\n"
            f"Step: {step}/{max_steps}\n"
            f"Recent History:\n{hist_block}\n\n"
            f"Active Tab Snapshot:\n{obs.manifest}\n\n"
            f"Visible Text Excerpt:\n{obs.text_excerpt[:1000]}"
            + (f"\n\nNote: {note}" if note else "")
        )

    async def run_goal(self, goal: str) -> str:
        """Run the observe-plan-act loop until done, cancelled, or max_steps reached."""
        self._running = True
        self._cancelled = False
        self._steps = []
        goal = clean_goal(goal)
        segments = skills.split_open_goals(goal) or [goal]
        self._publish("running", goal)
        final, state = "Reached the maximum number of browser steps.", "done"

        try:
            await self.session.start()
            for index, segment in enumerate(segments):
                run = _GoalRun(goal=segment, single_action=_is_single_action_goal(segment))
                finished = False
                for step in range(1, self.max_steps + 1):
                    outcome = await self._step(run, step)
                    if outcome is not None:
                        final = outcome
                        finished = True
                        break
                if not finished:
                    state = "failed"
                    break
                if self._cancelled:
                    break
                if index < len(segments) - 1:
                    self._publish("running", goal)
        except asyncio.CancelledError:
            final = "Cancelled."
        except Exception as exc:
            logger.warning("Browser goal failed: %s", exc)
            final, state = f"Browser task failed: {exc}", "failed"
        finally:
            self._running = False
        if self._cancelled or final == "Cancelled.":
            state = "stopped"
        self._log(goal, {"final": final, "state": state})
        self._steps.append({"n": len(self._steps) + 1, "label": "", "detail": final[:120], "outcome": state})
        self._publish(state, goal)
        self._say(final)
        return final

    def _finish(self, message: str) -> str:
        return message

    def _emit_call(
        self, step: int, action: AgentAction, outcome: str, ok: bool, run_s: float, think_s: float
    ) -> None:
        TOOLS.emit(
            ToolCall(
                n=step,
                tool=action.tool,
                target=(action.ref or action.url or action.key or action.text)[:200],
                outcome=outcome[:300],
                ok=ok,
                thought=action.thought[:1200],
                model=str(getattr(self.planner, "model_name", "")),
                think_s=think_s,
                run_s=run_s,
            )
        )

    def _record(self, goal: str, step: int, action: AgentAction, outcome: str, url: str) -> None:
        target = action.ref or action.url or action.key or action.text
        self._steps.append({"n": step, "label": action.tool, "detail": target[:60], "outcome": outcome[:80]})
        self._log(goal, {"step": step, "tool": action.tool, "target": target, "url": url, "outcome": outcome})
        self._publish("running", goal)

    async def _step(self, run: _GoalRun, step: int) -> str | None:
        """Run one observe-plan-act step; return a final message when the goal ends."""
        if self._cancelled:
            return self._finish("Cancelled.")

        additions = self._take_steers()
        if additions:
            run.additions.extend(additions)
            run.open_goal = False  # a follow-up makes the goal multi-step
            run.history.append("User added: " + "; ".join(additions))

        obs = await self.session.observe()
        obs.manifest = skills.curate(obs.manifest)
        planned_at = time.monotonic()
        if not run.open_goal:
            blocked = skills.dead_end(obs.title, obs.manifest, run.goal)
            if blocked:
                message = skills.ask_message(blocked)
                self._emit_call(
                    step, AgentAction(tool="ask_user", text=message, thought=blocked),
                    message, True, 0.0, 0.0,
                )
                return self._finish(message)
        quick = reflex(run.goal) if step == 1 else None
        if quick is not None:
            fields, run.finish_after_first = quick
            action = AgentAction(**fields)
            run.think_s = 0.0
            return await self._act(run, step, action, obs, skip_guard=True)

        # Hook: resolve a named site in the user's browser instead of asking the
        # model to invent a URL. Recipes answer instantly; otherwise Google does.
        if (
            (run.theater or run.fullscreen)
            and not run.play_query
            and "watch?v=" in (obs.url or "")
        ):
            suffix = await self._apply_view_mode(run, obs)
            return self._finish("Done" + suffix)

        if run.latest and run.play_query and not run.latest_applied and "/results" in (obs.url or ""):
            ref, label = skills.pick_control(obs.manifest, r"recently uploaded")
            if ref:
                run.latest_applied = True
                return await self._act(
                    run, step, AgentAction(tool="click", ref=ref, text=label), obs
                )

        if run.play_query and step > 1:
            ref, label = skills.pick_video(
                obs.manifest, run.play_query,
                exclude=run.tried_videos, exclude_labels=run.tried_titles,
            )
            if ref:
                run.pending_video_ref = ref
                action = AgentAction(tool="click", ref=ref, text=label, thought=f"Play {label}.")
                return await self._act(run, step, action, obs)

        if run.open_goal and step == 1 and not run.opened_url and not run.searched:
            resolved = await skills.resolve_open(
                run.goal, self.session, new_tab=run.wants_tab and not run.tab_opened
            )
            if resolved.action is not None:
                if run.wants_tab and resolved.via == "google":
                    run.tab_opened = True
                run.searched = run.searched or resolved.via == "google"
                action = AgentAction(**resolved.action)
                if resolved.observation is not None:
                    obs = resolved.observation
                return await self._act(run, step, action, obs, skip_guard=True)
            message = skills.ask_message(resolved.blocked or "not_found", resolved.query)
            self._emit_call(
                step, AgentAction(tool="ask_user", text=message, thought=resolved.blocked),
                message, True, 0.0, 0.0,
            )
            return self._finish(message)

        note = page_note(obs.url, run.wants_tab, run.tab_opened, run.searched)
        if run.done or run.blocked or run.learned:
            parts = []
            if run.done:
                parts.append("Done: " + "; ".join(run.done[-5:]))
            if run.blocked:
                parts.append("Blocked: " + "; ".join(run.blocked[-3:]))
            if run.learned:
                parts.append("Learned: " + "; ".join(run.learned[-3:]))
            note = (note + "\n" if note else "") + "\n".join(parts)
        catalog = skills.runtime_skill_catalog()
        if catalog:
            note = (note + "\n" if note else "") + "Skills: " + "; ".join(
                f"{entry['name']} ({entry['description']})" for entry in catalog
            )
        if run.additions:
            note = (note + "\n" if note else "") + "User additions: " + "; ".join(run.additions)
        prompt = self._build_user_prompt(run.goal, obs, run.history, step, self.max_steps, note)
        action = await self.planner(_SYSTEM_PROMPT, prompt, run.pending_image)
        run.think_s = time.monotonic() - planned_at
        run.pending_image = None

        if self._cancelled:
            return self._finish("Cancelled.")

        if action.tool == "harness_feedback":
            self._log_feedback(run.goal, step, action, obs)
            run.feedback_count += 1
            self._emit_call(step, action, action.text or "Harness feedback", True, 0.0, run.think_s)
            run.history.append(
                f"step {step}: harness_feedback ({action.feedback_kind}) {action.text}"
            )
            if run.feedback_count >= 2:
                return self._finish(action.text or "I need more information to continue.")
            return None

        if action.tool in ("done", "ask_user"):
            if (
                action.tool == "done"
                and not run.open_goal
                and skills.is_search_page(obs.url)
                and not skills.wants_search(run.goal)
                and run.done_rejections < 1
            ):
                run.done_rejections += 1
                run.history.append(
                    f"step {step}: done rejected. You are still on a search results page; "
                    "open the site the goal names instead of finishing."
                )
                self._emit_call(step, action, "Rejected: still on a search page", False, 0.0, run.think_s)
                return None
            fallback = "I need your help with this page." if action.tool == "ask_user" else "Done."
            self._emit_call(step, action, action.text or fallback, True, 0.0, run.think_s)
            return self._finish(action.text or fallback)

        if action.tool == "inspect_visual":
            run.pending_image = await self.session.screenshot_jpeg()
            run.history.append(f"step {step}: inspect_visual -> captured screenshot")
            self._emit_call(step, action, "Captured a screenshot", True, 0.0, run.think_s)
            return None

        return await self._act(run, step, action, obs)

    async def _act(
        self, run: _GoalRun, step: int, action: AgentAction, obs: PageObservation, skip_guard: bool = False
    ) -> str | None:
        if action.tool in ("navigate", "new_tab") and run.opened_url and not skip_guard:
            return self._finish(f"Opened {run.opened_url}.")

        if action.tool in ("search_web", "search_youtube"):
            query = skills.norm(action.text or action.url)
            if query and run.search_counts.get(query, 0) >= 1:
                if run.rejections < 2:
                    run.rejections += 1
                    run.history.append(
                        f"step {step}: {action.tool} rejected. Already searched that; "
                        "click a result instead of searching again."
                    )
                    return None
                return self._finish("Stopped repeating the same browser action.")
            run.search_counts[query] = run.search_counts.get(query, 0) + 1

        signature = skills.action_sig(action)
        repeated = action.tool in (
            "click", "press_key", "search_web", "navigate", "new_tab"
        ) and run.is_repeating(obs.url, action)
        known_failure = run.failed.get(signature)
        if (repeated or known_failure) and run.rejections < 2:
            run.rejections += 1
            kind = known_failure or "stale_ref"
            options = skills.recovery_options(kind, list(run.failed))
            redirect = skills.correction(kind, list(run.failed))
            run.history.append(f"step {step}: {action.tool} rejected. {redirect} Options: {'; '.join(options[:2])}")
            print(f"  [Browser] hook rejected step {step}: {action.tool} ({redirect})")
            return None
        if repeated or known_failure:
            return self._finish("Stopped repeating the same browser action.")

        ran_at = time.monotonic()
        succeeded, outcome = await self._attempt(run, action, obs.url)
        self._emit_call(step, action, outcome, succeeded, time.monotonic() - ran_at, run.think_s)
        print(
            f"  [Browser] step {step}: {action.tool}"
            f"({action.ref or action.url or action.text}) -> {outcome}"
        )
        target = (action.ref or action.url or action.text or "").strip()
        if succeeded:
            run.done.append(f"{action.tool} {target[:40]}".strip())
            del run.done[:-8]
        else:
            kind = run.failed.get(signature) or skills.classify(outcome) or "failed"
            run.blocked.append(f"{action.tool} {target[:40]} ({kind})".strip())
            del run.blocked[:-5]
            host = skills.host_of(action.url)
            if kind in ("dns", "wrong_site") and host:
                run.learned.append(f"{host} is not the target")
                del run.learned[:-5]
        run.history.append(f"step {step}: {action.tool} ({action.thought[:70]}) -> {outcome}")
        self._record(run.goal, step, action, outcome, obs.url)

        if action.tool == "search_web":
            run.searched = True
        if succeeded and run.finish_after_first:
            return self._finish("Done.")
        if (
            succeeded
            and run.play_query
            and action.tool == "click"
            and run.pending_video_ref
            and action.ref == run.pending_video_ref
        ):
            landing = await self.session.observe()
            if "watch?v=" not in (landing.url or ""):
                run.tried_videos.add(action.ref)
                run.tried_titles.add((action.text or "").strip())
                run.history.append(
                    f"step {step}: clicked a result but landed on {landing.url}; not a video"
                )
                await self._execute_tool(AgentAction(tool="go_back"))
                return None
            suffix = await self._apply_view_mode(run, landing)
            return self._finish(f"Playing {action.text or 'the video'}{suffix}")

        if succeeded and run.open_goal:
            if action.tool in ("navigate", "new_tab") and run.opened_url:
                return self._finish(f"Opened {run.opened_url}.")
            if action.tool == "click" and run.searched:
                # Hook: confirm the click actually landed on the named site.
                landing = await self.session.observe()
                if skills.landed(landing, run.goal):
                    return self._finish(f"Opened {landing.url}.")
                run.failed[signature] = "wrong_site"
                run.history.append(
                    f"step {step}: clicked a result but landed on {landing.url}, "
                    f"not {site_name(run.goal)}"
                )
                return None
        # A one-shot click/press/toggle must not bounce: finish after the first success.
        if succeeded and run.single_action and action.tool in _ONE_SHOT_TOOLS:
            return self._finish("Done.")
        return None

    @staticmethod
    def _as_new_tab(run: _GoalRun, action: AgentAction) -> AgentAction:
        """A requested new tab is opened by code, whatever page-loading tool the model chose."""
        if not run.wants_tab or run.tab_opened:
            return action
        if action.tool == "navigate":
            return action.model_copy(update={"tool": "new_tab"})
        if action.tool == "search_web":
            return action.model_copy(
                update={"tool": "new_tab", "url": skills.search_url_for(action.text or action.url)}
            )
        if action.tool == "search_youtube":
            return action.model_copy(
                update={"tool": "new_tab", "url": youtube_search_url(action.text or action.url)}
            )
        return action

    async def _apply_view_mode(self, run: _GoalRun, obs: PageObservation) -> str:
        """Toggle theater/full screen with the player button, then verify it."""
        wanted: list[str] = []
        if run.theater and not run.theater_done:
            run.theater_done = True
            ref, label = skills.pick_control(
                obs.manifest, r"theat(?:er|re)\s*mode", exclude=r"exit|default"
            )
            native = getattr(self.session, "click_native", None)
            if ref and native is not None:
                await native(ref)
            elif ref:
                await self._execute_tool(AgentAction(tool="click", ref=ref, text=label))
            else:
                await self._execute_tool(AgentAction(tool="press_key", key="t"))
            wanted.append("theater mode")
        if run.fullscreen and not run.fullscreen_done:
            run.fullscreen_done = True
            ref, label = skills.pick_control(
                obs.manifest, r"full\s*screen|fullscreen", exclude=r"exit"
            )
            native = getattr(self.session, "click_native", None)
            if ref and native is not None:
                await native(ref)
            elif ref:
                await self._execute_tool(AgentAction(tool="click", ref=ref, text=label))
            else:
                await self._execute_tool(AgentAction(tool="press_key", key="f"))
            wanted.append("full screen")
        if not wanted:
            return "."
        landing = await self.session.observe()
        confirmed = [mode for mode in wanted if skills.view_mode_engaged(landing.manifest, mode)]
        run.history.append(
            "view mode: " + ", ".join(wanted)
            + (" (confirmed)" if len(confirmed) == len(wanted) else " (unconfirmed)")
        )
        if len(confirmed) == len(wanted):
            return " in " + " and ".join(wanted) + "."
        return " (" + ", ".join(wanted) + " requested; couldn't confirm)."

    async def _attempt(
        self, run: _GoalRun, action: AgentAction, before_url: str = ""
    ) -> tuple[bool, str]:
        action = self._as_new_tab(run, action)
        if action.tool in ("navigate", "new_tab") and action.url:
            missing = await _unresolvable_host(action.url)
            if missing:
                if not run.open_goal:
                    # A multi-step goal: report the dead domain, never search
                    # the whole sentence just because one guess was wrong.
                    return False, f"{action.tool} -> failed: domain does not exist ({missing})"
                run.history.append(f"{action.tool} {action.url} rejected: {missing} does not exist; googling instead")
                run.searched = True
                query = site_name(run.goal) or run.goal
                return await self._attempt(run, AgentAction(tool="search_web", text=query), before_url)
        if run.open_goal and action.tool in ("navigate", "new_tab") and action.url:
            wrong = await site_check.mismatch(action.url, site_name(run.goal))
            if wrong:
                run.history.append(f"{action.tool} {action.url} rejected: {wrong}; googling instead")
                run.searched = True
                query = site_name(run.goal) or run.goal
                return await self._attempt(run, AgentAction(tool="search_web", text=query))
        if action.tool == "new_tab":
            run.tab_opened = True
        try:
            result = await self._execute_tool(action)
            good = not _FAILED_RE.search(result)
            if good and action.tool in ("navigate", "new_tab") and action.url:
                # The extension can answer "ok" before the tab really moved.
                landing = await self.session.observe()
                target_host = skills.host_of(action.url)
                here_host = skills.host_of(landing.url)
                if landing.url == before_url and target_host and target_host != here_host:
                    return False, f"{action.tool} -> failed: did not load {action.url} (still at {landing.url})"
            if good and action.tool in ("navigate", "new_tab") and action.url and not run.searched:
                run.opened_url = action.url
            return good, result
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("Browser tool %s failed: %s", action.tool, exc)
            return False, f"ERROR executing {action.tool}: {exc}"

    async def _execute_tool(self, action: AgentAction) -> str:
        if action.tool == "navigate":
            return await self.session.navigate(action.url)
        if action.tool == "search_youtube":
            return await self.session.navigate(youtube_search_url(action.text or action.url))
        if action.tool == "search_web":
            return await self.session.navigate(skills.search_url_for(action.text or action.url))
        if action.tool == "search_site":
            return await self.session.navigate(
                skills.site_search_url(action.site or action.text, action.text)
            )
        if action.tool == "ask_user":
            return f"Asked the user: {action.text}"
        if action.tool == "read_skill":
            return skills.read_runtime_skill(action.text or action.url)
        if action.tool == "harness_feedback":
            return f"Harness feedback: {action.text}"
        if action.tool == "click":
            return await self.session.click_ref(action.ref, fallback_text=action.text)
        if action.tool == "type":
            return await self.session.type_ref(
                action.ref, action.text, press_enter=action.press_enter
            )
        if action.tool == "select_option":
            return await self.session.select_option(action.ref, action.text)
        if action.tool == "set_checked":
            return await self.session.set_checked(action.ref, action.checked)
        if action.tool == "press_key":
            return await self.session.press_key(action.key or "Enter")
        if action.tool == "scroll":
            return await self.session.scroll(direction=action.direction, amount=action.amount)
        if action.tool == "go_back":
            return await self.session.go_back()
        if action.tool == "new_tab":
            return await self.session.new_tab(action.url)
        if action.tool == "close_tab":
            return await self.session.close_tab()
        if action.tool == "switch_tab":
            return await self.session.switch_tab(action.tab_index)
        return f"Unknown tool: {action.tool}"
