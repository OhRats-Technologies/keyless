"""Voice transcript dispatch, history recording, HUD updates, and captions gate."""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING

from rich.console import Console

from keyless.config import AppConfig
from keyless.core.history import ActionRecord, HistoryStore
from keyless.ipc.transcript import (
    append_debug_event,
    debug_events_path_for,
    write_assistant_state,
)
from keyless.models.reasoning import TAP, TOOLS, Thought, ToolCall
from keyless.routing.dispatcher import VoiceCommandRouter

if TYPE_CHECKING:
    from keyless.voice.tts import WoofSpeaker


def _load_transcript_overlay(path: Path) -> bool:
    return bool(AppConfig.load(Path(path)).transcript_overlay)


class CaptionsGate:
    """Read the live ``transcript_overlay`` setting at most once per TTL.

    Called per audio frame, so the cached value avoids a file read each frame
    while still applying a UI toggle within a second.
    """

    def __init__(
        self,
        settings_path: Path,
        *,
        ttl_s: float = 1.0,
        clock: Callable[[], float] = time.monotonic,
        load: Callable[[Path], bool] | None = None,
    ) -> None:
        self._settings_path = settings_path
        self._ttl_s = ttl_s
        self._clock = clock
        self._load = load or _load_transcript_overlay
        self._checked_at = float("-inf")
        self._enabled = False

    def __call__(self) -> bool:
        now = self._clock()
        if now - self._checked_at >= self._ttl_s:
            self._checked_at = now
            try:
                self._enabled = bool(self._load(self._settings_path))
            except Exception:
                self._enabled = False
        return self._enabled


class VoiceDispatcher:
    """Apply one transcript through the router, then record and speak the result."""

    def __init__(
        self,
        router: VoiceCommandRouter,
        *,
        console: Console,
        pointer: object,
        recording: object | None = None,
        speak_replies: bool = False,
        history: HistoryStore | None = None,
        assistant_path: Path | None = None,
    ) -> None:
        self.router = router
        self.history = history
        self.assistant_path = assistant_path
        self.console = console
        self.pointer = pointer
        self.recording = recording
        self.speak_replies = speak_replies
        self.speaker: WoofSpeaker | None = None
        self._turn_transcript = ""
        self._collecting = False
        self._thoughts: dict[int, Thought] = {}
        self._last_hud_write = 0.0
        self._agent_row: int | None = None
        self._agent_thoughts: list[dict[str, object]] = []
        self._agent_calls: list[dict[str, object]] = []
        TAP.subscribe(self._on_thought)
        TOOLS.subscribe(self._on_tool_call)

    def _on_thought(self, thought: Thought) -> None:
        """Mirror live model reasoning to the HUD and keep it for the history record."""
        if self._collecting:
            self._thoughts[thought.stream_id] = thought
        elif thought.done and self._agent_row is not None and self.history is not None:
            # The browser agent plans after the turn returned: attach its reasoning to that row.
            self._agent_thoughts.append(self._thought_json(thought))
            try:
                self.history.merge_details(self._agent_row, {"thoughts": self._agent_thoughts})
            except sqlite3.Error:
                pass
        now = time.monotonic()
        if not thought.done and now - self._last_hud_write < 0.12:
            return
        self._last_hud_write = now
        if thought.done and self.assistant_path is not None:
            append_debug_event(
                debug_events_path_for(self.assistant_path),
                {
                    "seq": int(time.time() * 1000),
                    "kind": "thought",
                    "timestamp_s": round(time.time(), 3),
                    "stream_id": thought.stream_id,
                    "model": thought.model,
                    "text": thought.text[:6000],
                    "done": True,
                    "seconds": round(thought.seconds, 3),
                },
            )
        self._publish_hud(
            phase="thinking",
            transcript=self._turn_transcript,
            reasoning=thought.text,
            model=thought.model,
        )

    def _on_tool_call(self, call: ToolCall) -> None:
        """Record each browser-agent tool call (with its reasoning) on the history row."""
        entry = {
            "n": call.n,
            "tool": call.tool,
            "target": call.target,
            "outcome": call.outcome,
            "ok": call.ok,
            "thought": call.thought,
            "model": call.model,
            "think_s": round(call.think_s, 2),
            "run_s": round(call.run_s, 2),
        }
        self._agent_calls.append(entry)
        if self.assistant_path is not None:
            append_debug_event(
                debug_events_path_for(self.assistant_path),
                {
                    "seq": int(time.time() * 1000),
                    "kind": "tool",
                    "timestamp_s": round(time.time(), 3),
                    **entry,
                },
            )
        self._flush_calls()

    def _flush_calls(self) -> None:
        if self._agent_row is None or self.history is None:
            return
        try:
            self.history.merge_details(self._agent_row, {"calls": list(self._agent_calls)})
        except sqlite3.Error:
            pass

    @staticmethod
    def _thought_json(t: Thought) -> dict[str, object]:
        return {"model": t.model, "seconds": round(t.seconds, 1), "text": t.text[:6000]}

    def _thought_details(self) -> list[dict[str, object]]:
        return [self._thought_json(t) for t in self._thoughts.values() if t.done]

    def pop(self, message: str) -> None:
        self.console.print(f"[green]{message}[/green]")
        self.pointer.click(1)  # type: ignore[attr-defined]

    def _publish_hud(
        self,
        *,
        phase: str,
        transcript: str,
        reasoning: str = "",
        response: str = "",
        action: str = "",
        target: str = "",
        coords: tuple[int, int] | None = None,
        model: str = "",
    ) -> None:
        if self.assistant_path is None:
            return
        resolved_model = model
        if not resolved_model:
            llm_agent = getattr(self.router, "llm", None)
            prov = getattr(llm_agent, "provider", None) if llm_agent is not None else None
            resolved_model = str(getattr(prov, "model", "") or "")
        write_assistant_state(
            self.assistant_path,
            phase=phase,
            transcript=transcript,
            reasoning=reasoning,
            response=response,
            action=action,
            target=target,
            coords=coords,
            model=resolved_model,
        )

    def handle(
        self, transcript: str, *, accepted: bool = True, record: bool = True
    ) -> object | None:
        started = time.monotonic()
        clean = transcript.strip()
        self._turn_transcript = clean
        self._thoughts = {}
        self._agent_row = None
        self._agent_thoughts = []
        self._agent_calls = []
        self._collecting = True
        try:
            return self._handle(transcript, clean, started, accepted=accepted, record=record)
        finally:
            self._collecting = False

    def _handle(
        self, transcript: str, clean: str, started: float, *, accepted: bool, record: bool
    ) -> object | None:
        if clean:
            self._publish_hud(
                phase="thinking",
                transcript=clean,
                reasoning="Analyzing command...",
            )
        try:
            result = self.router.dispatch(transcript)
        except Exception as exc:
            self.console.print(f"  -> [red]Dispatch error: {exc}[/red]")
            self._log(transcript, "error", str(exc), started, success=False)
            self._publish_hud(
                phase="error",
                transcript=clean,
                reasoning="Command failed",
                response=str(exc),
            )
            return None
        self.console.print(f"  -> [bold]{result.route}[/bold]: {result.detail}")
        if result.route not in ("empty", "ignored"):
            payload = result.payload if isinstance(getattr(result, "payload", None), dict) else {}
            failed = result.route in ("error", "unmatched", "gaze_vlm_miss", "os_window_miss", "tab_miss")
            tier = str(payload.get("via") or payload.get("tier") or "")
            if not tier:
                if result.route in ("assistant", "terminal", "browser_agent"):
                    tier = "llm"
                elif result.route == "gaze_vlm_click":
                    tier = "vlm"
                elif result.route == "deterministic":
                    tier = "direct"
            target = str(payload.get("target") or payload.get("command") or "")
            details: dict[str, object] = {}
            for key in ("via", "intent", "action", "x", "y", "tier", "target", "command", "text"):
                val = payload.get(key)
                if val is not None and val != "":
                    details[key] = val
            if isinstance(payload.get("steps"), list):
                details["steps"] = [
                    {
                        "route": s.get("route", ""),
                        "detail": s.get("detail", ""),
                    }
                    for s in payload["steps"]
                    if isinstance(s, dict)
                ]
            thoughts = self._thought_details()
            if thoughts:
                details["thoughts"] = thoughts
            row_id = self._log(
                transcript,
                result.route,
                result.detail,
                started,
                success=not failed,
                tier=tier,
                target=target,
                details=details or None,
            )
            if result.route == "browser_agent":
                self._agent_row = row_id
                self._flush_calls()
            coords: tuple[int, int] | None = None
            if payload.get("x") is not None and payload.get("y") is not None:
                try:
                    coords = (int(payload["x"]), int(payload["y"]))
                except (TypeError, ValueError):
                    coords = None
            phase = (
                "error"
                if failed
                else "responding"
                if result.route in ("assistant", "terminal", "browser_agent")
                else "acting"
            )
            via_label = {
                "llm_vision": "Screenshot LLM",
                "llm": "LLM",
                "vlm": "Vision",
                "direct": "Direct action",
            }.get(tier, tier or result.route)
            intent_label = str(payload.get("intent") or payload.get("action") or result.route)
            reasoning_parts = [via_label, intent_label]
            if target:
                reasoning_parts.append(target)
            if coords is not None:
                reasoning_parts.append(f"({coords[0]}, {coords[1]})")
            self._publish_hud(
                phase=phase,
                transcript=clean,
                reasoning=" - ".join(p for p in reasoning_parts if p),
                response=result.detail,
                action=str(payload.get("action") or result.route),
                target=target,
                coords=coords,
            )
        elif result.route == "ignored":
            self._publish_hud(phase="idle", transcript="", reasoning="", response="")
        if record and self.recording is not None:
            self.recording.record_voice(transcript, accepted=accepted)  # type: ignore[attr-defined]
        self.speak_result(result)
        return result

    def _log(
        self,
        transcript: str,
        route: str,
        detail: str,
        started: float,
        *,
        success: bool,
        tier: str = "",
        target: str = "",
        details: dict[str, object] | None = None,
    ) -> int | None:
        if self.history is None:
            return None
        record = ActionRecord(
            transcript=transcript.strip(),
            route=route,
            target=target,
            result=detail,
            latency_ms=(time.monotonic() - started) * 1000.0,
            tier=tier,
            success=success,
            details=details,
        )
        try:
            return self.history.add(record)
        except sqlite3.Error as exc:
            self.console.print(f"[yellow]Activity not saved: {exc}[/yellow]")
            return None

    def speak_result(self, result: object) -> None:
        if self.speaker is None or not self.speak_replies:
            return
        payload = getattr(result, "payload", None) or {}
        route = getattr(result, "route", "")
        detail = getattr(result, "detail", "")
        if payload.get("spoken") or route == "assistant":
            self.speaker.speak(detail, interrupt=True)
        elif route == "terminal" and payload.get("command"):
            self.speaker.speak("Typed shell command.", interrupt=True)




__all__ = ["CaptionsGate", "VoiceDispatcher", "_load_transcript_overlay"]
