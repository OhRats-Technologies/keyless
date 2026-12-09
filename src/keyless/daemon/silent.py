"""Cross-platform Silent Mode runtime: long blinks + head angles + screen-aware LLM."""

from __future__ import annotations

import logging
import shutil
import subprocess
import threading
import time
from typing import Any, Protocol

from rich.console import Console

from keyless.browser.bridge import BrowserBridge
from keyless.config import AppConfig, current_paths
from keyless.core.history import ActionRecord, HistoryStore
from keyless.daemon.components import create_browser_runtime, desktop_bridge
from keyless.daemon.gaze_hub import GazeHub
from keyless.gaze import GazeFrame
from keyless.gaze.channel import FLAG_FACE_DETECTED
from keyless.ipc.transcript import (
    assistant_path_for,
    write_assistant_state,
    write_transcript,
)
from keyless.models.providers.selection import resolve_gaze_vlm_role, resolve_text_role
from keyless.platform.base import DisplayLayout
from keyless.platform.router import current_host, monitor_at_point
from keyless.routing.dispatcher import VoiceCommandRouter
from keyless.routing.llm import LLMAgent
from keyless.routing.silent_assistant import SilentBlinkAssistant, SilentProposal
from keyless.routing.silent_screen import collect_screen_state
from keyless.targeting import LlmGrounding, TargetingService
from keyless.vision.blink_gestures import (
    BlinkEvent,
    BlinkGestureConfig,
    BlinkGestureDetector,
    GazeDwellTracker,
    HeadGestureConfig,
    HeadGestureDetector,
)
from keyless.vision.ui_detector import GazeUIDetector

logger = logging.getLogger(__name__)


class SilentRuntime(Protocol):
    """What DaemonSession needs from Silent Mode."""

    def start(self) -> bool: ...

    def stop(self) -> None: ...


class _SilentMailbox:
    """Coalescing single-slot mailbox: gestures preempt dwells, latest dwell overwrites stale ones."""

    def __init__(self) -> None:
        self._cond = threading.Condition()
        self._gesture: BlinkEvent | None = None
        self._dwell: tuple[float, float] | None = None
        self._stopped = False

    def put_gesture(self, event: BlinkEvent) -> None:
        with self._cond:
            self._gesture = event
            self._dwell = None
            self._cond.notify()

    def put_dwell(self, gaze_xy: tuple[float, float]) -> None:
        with self._cond:
            if self._gesture is None:
                self._dwell = gaze_xy
                self._cond.notify()

    def get(self, timeout: float = 0.05) -> tuple[str, object] | None:
        with self._cond:
            if self._gesture is None and self._dwell is None and not self._stopped:
                self._cond.wait(timeout=timeout)
            if self._stopped:
                return None
            if self._gesture is not None:
                ev = self._gesture
                self._gesture = None
                return ("blink", ev)
            if self._dwell is not None:
                xy = self._dwell
                self._dwell = None
                return ("dwell", xy)
            return None

    def stop(self) -> None:
        with self._cond:
            self._stopped = True
            self._cond.notify_all()


_SILENT_TO_HUD_PHASE = {
    "ready": "silent",
    "act": "acting",
    "navigate": "navigate",
    "confirm": "confirm",
    "busy": "thinking",
    "done": "responding",
    "error": "error",
}


class SilentChain:
    """Hands-free, speech-free desktop & browser controller driven by GazeHub frames."""

    def __init__(
        self,
        config: AppConfig,
        *,
        console: Console,
        hub: GazeHub,
        pointer: object,
        layout: DisplayLayout,
        bridge: BrowserBridge | None,
        enable_vision: bool,
    ) -> None:
        self.config = config
        self.console = console
        self.hub = hub
        self.pointer = pointer
        self.layout = layout
        self.bridge = bridge
        self.enable_vision = enable_vision

        self._paths = current_paths()
        self._history = HistoryStore(self._paths)
        self._ax_bridge = desktop_bridge()
        self._vlm_provider: Any = None
        self._browser_vision: Any = None
        self._targeting: TargetingService | None = None
        self._browser_runtime: Any = None
        self._native_hud: Any = None
        self._notify_bin = shutil.which("notify-send") if current_host() == "linux" else None

        self._mailbox = _SilentMailbox()
        self._thread: threading.Thread | None = None
        self._running = False

        self._blink_detector = BlinkGestureDetector(
            BlinkGestureConfig(
                close_threshold=config.blink_close_threshold,
                open_threshold=config.blink_open_threshold,
                require_both_eyes=config.blink_require_both_eyes,
                enable_double_blink=config.blink_enable_double_blink,
                yes_min_ms=config.blink_yes_min_ms,
                yes_max_ms=config.blink_yes_max_ms,
            )
        )
        self._head_detector: HeadGestureDetector | None = (
            HeadGestureDetector(
                HeadGestureConfig(
                    yaw_threshold_deg=config.head_yaw_threshold_deg,
                    pitch_threshold_deg=config.head_pitch_threshold_deg,
                    min_hold_ms=config.head_gesture_min_ms,
                    max_hold_ms=config.head_gesture_max_ms,
                    invert_yaw=config.head_invert_yaw,
                    invert_pitch=config.head_invert_pitch,
                )
            )
            if config.head_gestures_enabled
            else None
        )
        self._dwell_tracker: GazeDwellTracker | None = (
            GazeDwellTracker(
                dwell_ms=config.blink_dwell_propose_ms,
                radius_px=130.0,
                shift_px=110.0,
                cooldown_ms=1500.0,
            )
            if config.blink_dwell_propose_ms > 0.0
            else None
        )

        self._assistant = self._build_assistant()

    def _build_assistant(self) -> SilentBlinkAssistant:
        vlm_enabled = False
        if self.config.gaze_vlm_enabled:
            role = resolve_gaze_vlm_role(self.config)
            if role.reasons:
                self.console.print(
                    "[yellow]Silent VLM disabled: " + " ".join(role.reasons) + "[/yellow]"
                )
            else:
                vlm_enabled = True
                self._browser_vision = role.provider
                from keyless.models.providers.ollama import OllamaProvider

                if not isinstance(role.provider, OllamaProvider):
                    self._vlm_provider = role.provider

        text_role = resolve_text_role(self.config)
        if text_role.reasons:
            self.console.print(
                "[yellow]Text LLM unavailable: "
                + " ".join(text_role.reasons)
                + " Silent mode requires a configured LLM provider.[/yellow]"
            )

        self._targeting = TargetingService(
            detector=GazeUIDetector(),
            dom_bridge=self.bridge,
            desktop_atspi=self._ax_bridge,
            layout=self.layout,
            crop=(self.config.gaze_crop_w, self.config.gaze_crop_h),
            keyword_threshold=self.config.gaze_keyword_threshold,
            llm=LlmGrounding(
                model_name=self.config.gaze_vlm_model,
                provider=self._vlm_provider if vlm_enabled else None,
                text_provider=text_role.provider,
            ),
        )
        llm = LLMAgent(text_role.provider)

        transcript_path = self._paths.transcript_path
        assistant_path = assistant_path_for(transcript_path)
        if self.bridge is not None:
            self._browser_runtime = create_browser_runtime(
                self.config,
                text_provider=text_role.provider,
                vision_provider=self._browser_vision,
                speak=None,  # Strictly silent
                bridge=self.bridge,
                assistant_path=assistant_path,
            )

        router = VoiceCommandRouter(
            pointer=self.pointer,  # type: ignore[arg-type]
            llm_agent=llm,
            gaze_provider=self.hub.gaze if self.enable_vision else None,
            dictate_unprefixed=False,
            targeting=self._targeting,
            gaze_state_provider=self.hub.vlm_state if self.enable_vision else None,
            firefox_bridge=self.bridge,
            browser_runtime=self._browser_runtime,
        )

        def read_screen(include_screenshot: bool = False):
            gaze_xy = self.hub.current_xy()
            mon = monitor_at_point(self.layout, gaze_xy[0], gaze_xy[1])
            return collect_screen_state(
                gaze_xy=gaze_xy,
                targeting=self._targeting,
                desktop_atspi=self._ax_bridge,
                browser_bridge=self.bridge,
                monitor_rect=(mon.x, mon.y, mon.width, mon.height),
                include_screenshot=include_screenshot,
            )

        def on_display(text: str, source: str, meta: dict[str, Any] | None = None) -> None:
            info = dict(meta or {})
            write_transcript(transcript_path, text, source=source, final=True, meta=info)
            mode = str(info.get("mode") or "act")
            phase = _SILENT_TO_HUD_PHASE.get(mode, "acting")
            primary = str(info.get("primary") or text)
            alts = [str(a) for a in (info.get("alternatives") or []) if str(a).strip()]
            hint = str(info.get("hint") or "")
            context = str(info.get("context") or "")
            reasoning = f"Next (Head L): {' · '.join(alts[:2])}" if alts else context
            response_body = f"{primary}\n{hint}" if hint and mode != "done" else primary
            target = info.get("target")
            coords = (
                (int(target["x"]), int(target["y"]))
                if isinstance(target, dict) and "x" in target and "y" in target
                else None
            )
            write_assistant_state(
                assistant_path,
                phase=phase,
                transcript=str(info.get("command") or primary),
                reasoning=reasoning,
                response=response_body,
                action=str(info.get("command") or ""),
                target=primary,
                coords=coords,
                model="silent",
            )
            self.console.print(f"[magenta][Silent][/magenta] {text}")
            if self._notify_bin and mode in ("confirm", "error"):
                try:
                    subprocess.Popen(
                        [self._notify_bin, "-t", "3500", "-u", "low", "Keyless Silent Mode", primary],
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                except OSError:
                    pass

        def on_executed(proposal: SilentProposal, route: str, detail: str) -> None:
            try:
                self._history.add(
                    ActionRecord(
                        transcript=f"[silent] {proposal.command}",
                        route=route,
                        target=proposal.summary,
                        result=detail,
                        success=True,
                    )
                )
            except Exception:
                logger.debug("Silent history write failed", exc_info=True)

        return SilentBlinkAssistant(
            router=router,
            state_reader=read_screen,
            llm_agent=llm,
            vlm_provider=self._browser_vision,
            pointer=self.pointer,
            browser_bridge=self.bridge,
            desktop_atspi=self._ax_bridge,
            on_display=on_display,
            on_action_executed=on_executed,
        )

    def _hud_dead_zone(self, gx: float, gy: float) -> tuple[float, float, float, float]:
        mon = monitor_at_point(self.layout, gx, gy)
        w = min(820.0, float(mon.width) * 0.7)
        h = 260.0
        x = float(mon.x) + (float(mon.width) - w) * 0.5
        y = float(mon.y + mon.height) - h
        return (x, y, w, h)

    def _on_frame(self, frame: GazeFrame) -> None:
        now_s = time.monotonic()
        face_visible = bool(frame.flags & FLAG_FACE_DETECTED)
        gaze_xy = (float(frame.x), float(frame.y))
        is_blinking = max(float(frame.blink_left), float(frame.blink_right)) >= self.config.blink_close_threshold

        ev = self._blink_detector.update(
            frame.blink_left,
            frame.blink_right,
            now_s,
            face_detected=face_visible,
            gaze_xy=gaze_xy,
        )
        if ev is None and self._head_detector is not None:
            ev = self._head_detector.update(
                frame.yaw_deg,
                frame.pitch_deg,
                now_s,
                face_detected=face_visible,
                is_blinking=is_blinking,
                gaze_xy=gaze_xy,
            )
        if ev is not None:
            self._mailbox.put_gesture(ev)
            if self._dwell_tracker is not None:
                self._dwell_tracker.note_emitted(ev.gaze_xy or gaze_xy, now_s)
            return
        if self._dwell_tracker is not None:
            head_busy = self._head_detector is not None and self._head_detector.is_active
            dwelled = self._dwell_tracker.update(
                gaze_xy,
                now_s,
                face_detected=face_visible,
                is_blinking=(is_blinking or head_busy),
                ignore_rect=self._hud_dead_zone(gaze_xy[0], gaze_xy[1]),
            )
            if dwelled is not None:
                self._mailbox.put_dwell(dwelled)

    def _worker(self) -> None:
        while self._running:
            item = self._mailbox.get(timeout=0.05)
            if item is None:
                continue
            kind, payload = item
            try:
                if kind == "blink" and isinstance(payload, BlinkEvent):
                    outcome = self._assistant.handle_blink(payload)
                    src = (
                        f"Head {payload.direction} ({payload.peak_deg:.1f}deg)"
                        if payload.source == "head"
                        else f"Long blink ({payload.duration_s * 1000:.0f}ms)"
                    )
                    self.console.print(
                        f"[cyan]{src} -> {payload.gesture.value}:[/cyan] {outcome.detail}"
                    )
                elif kind == "dwell" and isinstance(payload, tuple):
                    self._assistant.handle_dwell((float(payload[0]), float(payload[1])))
            except Exception as exc:
                self.console.print(f"  -> [red]Silent mode error: {exc}[/red]")

    def start(self) -> bool:
        if self._running:
            return True
        self._running = True
        self.hub.add_frame_listener(self._on_frame)
        if current_host() == "macos":
            try:
                from keyless.platform.macos.assistant_hud import NativeAssistantHud

                hud = NativeAssistantHud(self._paths.transcript_path.parent)
                if hud.start():
                    self._native_hud = hud
            except Exception:
                pass
        self._assistant.announce_ready()
        self.console.print(
            "[green]Silent Mode active[/green] "
            "(Long blink = Yes | Head L = Next | Head R = Navigate | Head U/D = Scroll; mic/TTS off)"
        )
        self._thread = threading.Thread(
            target=self._worker, name="keyless-silent-mode", daemon=True
        )
        self._thread.start()
        return True

    def stop(self) -> None:
        self._running = False
        self.hub.remove_frame_listener(self._on_frame)
        self._mailbox.stop()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None
        if self._native_hud is not None:
            try:
                self._native_hud.stop()
            except Exception:
                pass
            self._native_hud = None
        if self._vlm_provider is not None:
            try:
                self._vlm_provider.close()
            except Exception:
                pass
        if self._targeting is not None:
            try:
                self._targeting.close()
            except Exception:
                pass
        if self._browser_runtime is not None:
            try:
                self._browser_runtime.shutdown()
            except Exception:
                pass


def build_silent_runtime(
    config: AppConfig,
    *,
    console: Console,
    hub: GazeHub,
    pointer: object,
    layout: DisplayLayout,
    bridge: BrowserBridge | None,
    enable_vision: bool,
) -> SilentRuntime:
    return SilentChain(
        config,
        console=console,
        hub=hub,
        pointer=pointer,
        layout=layout,
        bridge=bridge,
        enable_vision=enable_vision,
    )


__all__ = ["SilentChain", "SilentRuntime", "build_silent_runtime"]
