"""Voice stack assembly: STT, TTS, router, and the two listening modes.

``VoiceChain`` is built once by the daemon and started/stopped as a unit. It owns
the pieces that have a lifetime (audio streams, the listener worker, the VLM
thread pool) so the daemon only has to wire and call ``start``/``stop``.
"""

from __future__ import annotations

import queue
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Protocol

import numpy as np
from rich.console import Console

from keyless.voice.active_listener import ActiveVoiceListener
from keyless.voice.earcons import Earcon, Earcons
from keyless.voice.pop_detector import PopTriggerStateMachine
from keyless.voice.audio_io import UnifiedAudioService
from keyless.config import AppConfig, current_paths
from keyless.core.history import HistoryStore
from keyless.browser.bridge import BrowserBridge
from keyless.ipc.transcript import (
    assistant_path_for,
    level_path_for,
    write_level,
    write_transcript,
)
from keyless.models.providers.selection import resolve_gaze_vlm_role, resolve_text_role
from keyless.platform.base import DisplayLayout
from keyless.platform.router import current_host
from keyless.routing.dispatcher import VoiceCommandRouter
from keyless.routing.llm import LLMAgent
from keyless.targeting import LlmGrounding, TargetingService
from keyless.vision.ui_detector import GazeUIDetector
from keyless.voice.stt.factory import SttModelMissing, create_stt_engine

from keyless.daemon.components import create_browser_runtime, desktop_bridge
from keyless.daemon.dispatcher import CaptionsGate, VoiceDispatcher
from keyless.daemon.gaze_hub import GazeHub

if TYPE_CHECKING:
    from keyless.voice.tts import WoofSpeaker


class VoiceRuntime(Protocol):
    """What the daemon needs from a voice stack."""

    def start(self) -> bool: ...

    def stop(self) -> None: ...


class VoiceChain:
    """The real voice stack behind :class:`VoiceRuntime`."""

    def __init__(
        self,
        config: AppConfig,
        *,
        console: Console,
        hub: GazeHub,
        pointer: object,
        layout: DisplayLayout,
        bridge: BrowserBridge | None,
        recording: object | None,
        enable_vision: bool,
        dictate_unprefixed: bool,
    ) -> None:
        self.config = config
        self.console = console
        self.hub = hub
        self.pointer = pointer
        self.layout = layout
        self.bridge = bridge
        self.enable_vision = enable_vision
        self._dictate_unprefixed = dictate_unprefixed
        self._speaker: WoofSpeaker | None = None
        self._stt = None
        self._listener: ActiveVoiceListener | None = None
        self._event_stop: threading.Event | None = None
        self._event_thread: threading.Thread | None = None
        self._audio_svc: UnifiedAudioService | None = None
        self._ptt = None
        self._earcons = Earcons(enabled=lambda: AppConfig.load().sound_effects)
        self._vlm_provider = None
        self._d1 = None
        self._native_hud = None
        self._targeting: TargetingService | None = None
        self._browser_runtime = None
        self._click_overlay = None
        self._click_hide_timer: threading.Timer | None = None
        self._click_lock = threading.Lock()
        self._dispatcher = self._build_router(recording)

    def _on_before_click(self, x: int, y: int) -> None:
        """Show the cua-driver cursor at ``(x, y)`` when clicking a resolved target."""
        ack = getattr(self.pointer, "acknowledge", None)
        if callable(ack):
            try:
                ack(float(x), float(y))
            except Exception:
                pass
            return
        if current_host() != "macos":
            return
        from keyless.input.pointer import DryRunPointerBackend

        if isinstance(self.pointer, DryRunPointerBackend):
            return
        with self._click_lock:
            overlay = self._click_overlay
            if overlay is None:
                try:
                    from keyless.platform.cua.agent_cursor.overlay import AgentCursorOverlay
                    from keyless.platform.macos.gaze_cursor import claim_eye_cursor

                    available, _reason = AgentCursorOverlay.available()
                    if not available:
                        return
                    ownership = claim_eye_cursor(current_paths().cache_dir)
                    if ownership is None:
                        return
                    overlay = AgentCursorOverlay()
                    overlay.ownership = ownership
                    self._click_overlay = overlay
                except Exception:
                    return
            if self._click_hide_timer is not None:
                self._click_hide_timer.cancel()
            try:
                overlay.set_visible(True)
                overlay.acknowledge_at(float(x), float(y))
            except Exception:
                return

            def _hide() -> None:
                with self._click_lock:
                    if self._click_overlay is not None:
                        try:
                            self._click_overlay.set_visible(False)
                        except Exception:
                            pass

            timer = threading.Timer(1.2, _hide)
            timer.daemon = True
            self._click_hide_timer = timer
            timer.start()

    # -- construction ------------------------------------------------------

    def _build_router(self, recording: object | None) -> VoiceDispatcher:
        gaze_provider = self.hub.gaze if self.enable_vision else None
        vlm_enabled = False
        browser_vision = None
        if self.config.gaze_vlm_enabled:
            role = resolve_gaze_vlm_role(self.config)
            if role.reasons:
                self.console.print(
                    "[yellow]Gaze VLM disabled: "
                    + " ".join(role.reasons)
                    + " Tier-0 DOM, Tier-1 OCR, and AT-SPI still active.[/yellow]"
                )
            else:
                vlm_enabled = True
                browser_vision = role.provider
                # Local Ollama keeps the strict JSON-schema path in LlmGrounding.
                from keyless.models.providers.ollama import OllamaProvider

                if not isinstance(role.provider, OllamaProvider):
                    self._vlm_provider = role.provider

        if current_host() == "macos":
            from keyless.models.d1_system1 import D1SystemOneClient

            d1 = D1SystemOneClient()
            if d1.python_bin is not None:
                self._d1 = d1
                d1.warm_async()

        self._targeting = TargetingService(
            detector=GazeUIDetector(),
            dom_bridge=self.bridge,
            desktop_atspi=desktop_bridge(),
            layout=self.layout,
            crop=(self.config.gaze_crop_w, self.config.gaze_crop_h),
            keyword_threshold=self.config.gaze_keyword_threshold,
            llm=(
                LlmGrounding(
                    model_name=self.config.gaze_vlm_model,
                    provider=self._vlm_provider,
                    system1=self._d1,
                )
                if (vlm_enabled or self._d1 is not None)
                else None
            ),
        )
        if vlm_enabled:
            self._warm_vlm_async()

        text_role = resolve_text_role(self.config)
        if text_role.reasons:
            self.console.print(
                "[yellow]Text LLM unavailable: "
                + " ".join(text_role.reasons)
                + " Deterministic commands still run.[/yellow]"
            )
        llm = LLMAgent(text_role.provider)
        if getattr(getattr(text_role.provider, "capabilities", None), "local", False) and getattr(text_role.provider, "id", "") == "mlx_vlm":
            threading.Thread(
                target=lambda: text_role.provider.warm(),
                name="mlx-vlm-warmup",
                daemon=True,
            ).start()
        if self.bridge is not None:
            self._browser_runtime = create_browser_runtime(
                self.config,
                text_provider=text_role.provider,
                vision_provider=browser_vision,
                speak=self._speak_browser,
                bridge=self.bridge,
                assistant_path=assistant_path_for(current_paths().transcript_path),
            )
        router = VoiceCommandRouter(
            pointer=self.pointer,
            llm_agent=llm,
            gaze_provider=gaze_provider,
            dictate_unprefixed=self._dictate_unprefixed,
            targeting=self._targeting,
            gaze_state_provider=self.hub.vlm_state if self.enable_vision else None,
            on_before_click=self._on_before_click,
            firefox_bridge=self.bridge,
            browser_runtime=self._browser_runtime,
            system1=self._d1,
        )
        return VoiceDispatcher(
            router,
            console=self.console,
            pointer=self.pointer,
            recording=recording,
            speak_replies=self.config.tts_speak_replies,
            history=HistoryStore(),
            assistant_path=assistant_path_for(current_paths().transcript_path),
        )

    def _warm_vlm_async(self) -> None:
        targeting = self._targeting

        def warm() -> None:
            assert targeting is not None
            if not targeting.warm_model():
                self.console.print(
                    f"[yellow]Warning: VLM '{self.config.gaze_vlm_model}' warmup failed. "
                    "Tier-0 DOM & Tier-1 OCR still active.[/yellow]"
                )

        threading.Thread(target=warm, name="vlm-warmup", daemon=True).start()

    def _speak_browser(self, message: str) -> None:
        if self._speaker is not None and self.config.tts_speak_replies:
            self._speaker.speak(message, interrupt=True)

    # -- lifecycle ---------------------------------------------------------

    def start(self) -> bool:
        try:
            self._stt = create_stt_engine(self.config).engine
        except SttModelMissing as exc:
            self.console.print(f"[red]{exc}[/red]")
            return False
        status = self._stt.status()
        self.console.print(f"STT: {status.name} ({status.device}/{status.compute_type})")
        self._start_tts()
        self._dispatcher.speaker = self._speaker
        self._earcons.prerender()
        if self.config.always_on_voice:
            self._start_always_on()
        else:
            self._start_push_to_talk()
        if current_host() == "macos":
            try:
                from keyless.platform.macos.assistant_hud import NativeAssistantHud

                hud = NativeAssistantHud(current_paths().transcript_path.parent)
                if hud.start():
                    self._native_hud = hud
            except Exception:
                pass
        self._earcons.play(Earcon.STOP)  # mic enabled: the key-release sound
        return True

    def _start_tts(self) -> None:
        if not self.config.tts_enabled:
            return
        try:
            from keyless.voice.tts import WoofSpeaker, tts_report

            if tts_report()["ready"]:
                self._speaker = WoofSpeaker(voice=self.config.tts_voice, enabled=True)
                self.console.print(
                    f"[green]TTS ready (Voice by Underdog Woof, voice={self.config.tts_voice})[/green]"
                )
            else:
                self.console.print(
                    "[yellow]TTS enabled but Underdog Woof weights missing "
                    "(run `keyless models download underdog-woof`).[/yellow]"
                )
        except Exception as exc:
            self.console.print(f"[yellow]TTS unavailable: {exc}[/yellow]")

    def _prewarm(self) -> None:
        if self._targeting is None:
            return
        state = self.hub.vlm_state()
        if state is not None:
            self._targeting.prewarm((state[0], state[1]))
        else:
            self._targeting.prewarm(self.hub.current_xy())

    def _start_always_on(self) -> None:
        transcript_path = current_paths().transcript_path
        level_path = level_path_for(transcript_path)
        self._listener = ActiveVoiceListener(
            on_speech_onset=self._prewarm,
            is_user_attending=self.hub.is_user_attending if self.enable_vision else None,
            enable_pop_click=self.config.enable_pop_click,
            require_command_prefix=(
                self.config.require_command_prefix and not self._dictate_unprefixed
            ),
            wake_word=self.config.wake_word_enabled and not self._dictate_unprefixed,
            on_wake=lambda: self._earcons.play(Earcon.START),
            audio_device=self.config.audio_device,
            stt_engine=self._stt,
            on_transcript=lambda text: write_transcript(transcript_path, text),
            on_partial=lambda text: write_transcript(transcript_path, text, final=False),
            on_level=lambda rms: write_level(level_path, rms),
            captions_enabled=CaptionsGate(current_paths().settings_path),
        )
        if self._speaker is not None:
            self._speaker._on_speaking_changed = self._listener.set_muted
        self.console.print(
            f"[green]ActiveVoiceListener ready ({self._listener.device}/"
            f"{self._listener.compute_type}) "
            f"| LLM={self._llm_backend} | pop_click={self.config.enable_pop_click}[/green]"
        )
        self._listener.start()
        self._event_stop = threading.Event()
        self._event_thread = threading.Thread(
            target=self._drain_events,
            name="voice-event-dispatcher",
            daemon=True,
        )
        self._event_thread.start()

    @property
    def _llm_backend(self) -> str:
        agent = self._dispatcher.router.llm_agent
        return agent.provider.id if agent is not None else "auto"

    def _drain_events(self) -> None:
        listener = self._listener
        stop = self._event_stop
        assert listener is not None and stop is not None
        while not stop.is_set():
            try:
                event = listener.events.get(timeout=0.05)
            except queue.Empty:
                continue
            if event.kind == "pop_click":
                self._dispatcher.pop("POP (75ms-vetoed) -> click")
            elif event.kind == "voice_command":
                self.console.print(
                    f"[cyan]Voice ({event.confidence:.2f}):[/cyan] {event.transcript!r}"
                )
                self._dispatcher.handle(event.transcript, accepted=True)

    def _start_push_to_talk(self) -> None:
        assert self._stt is not None
        info = self._stt.status()
        self.console.print(
            f"[green]STT ready ({info.device}/{info.compute_type}) "
            f"| LLM={self._llm_backend}[/green]"
        )
        pop = PopTriggerStateMachine(
            min_peak=self.config.pop_min_peak,
            min_rms=self.config.pop_min_rms,
        )
        transcript_path = current_paths().transcript_path

        def on_utterance(audio: np.ndarray) -> None:
            started = time.perf_counter()
            transcript = self._stt.transcribe(audio)  # type: ignore[union-attr]
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            if not transcript:
                return
            self.console.print(f"[cyan]STT ({elapsed_ms:.0f}ms):[/cyan] {transcript!r}")
            write_transcript(transcript_path, transcript)
            self._dispatcher.handle(transcript, record=False)

        self._audio_svc = UnifiedAudioService(
            pop_detector=pop,
            on_pop=lambda: self._dispatcher.pop("POP -> click"),
            on_utterance=on_utterance,
            device=self.config.audio_device,
        )

        def on_ptt_press() -> None:
            assert self._audio_svc is not None
            self._earcons.play(Earcon.START)
            self._audio_svc.begin_ptt()
            self._prewarm()

        def on_ptt_release() -> None:
            assert self._audio_svc is not None
            self._earcons.play(Earcon.STOP)
            self._audio_svc.end_ptt()

        if current_host() == "macos":
            from keyless.platform.macos.hotkeys import QuartzHotkeyMonitor, resolve_ptt_keycode

            key, keycode = resolve_ptt_keycode(self.config.ptt_hotkey)
            if keycode is None:
                self.console.print(
                    f"[yellow]No macOS keycode for {self.config.ptt_hotkey}; "
                    "using always-on voice.[/yellow]"
                )
                self._audio_svc = None
                self._start_always_on()
                return
            if key != self.config.ptt_hotkey.strip().upper():
                self.console.print(
                    f"[yellow]{self.config.ptt_hotkey} types text; using {key} for push-to-talk.[/yellow]"
                )
            from keyless.platform.macos.permissions import check_permission

            if getattr(check_permission("accessibility").state, "value", "") != "granted":
                self.console.print(
                    "[yellow]Push-to-talk needs Accessibility; grant it in System Settings, "
                    "or keep always-on voice on.[/yellow]"
                )
                self._audio_svc = None
                self._start_always_on()
                return
            self._ptt = QuartzHotkeyMonitor(keycode, on_ptt_press, on_ptt_release)
            if not self._ptt.start():
                self.console.print(
                    "[yellow]Push-to-talk needs Input Monitoring; grant it in System Settings "
                    "(Privacy & Security > Input Monitoring), or keep always-on voice on.[/yellow]"
                )
                self._audio_svc = None
                self._start_always_on()
                return
            self.console.print(
                f"PTT={key} | Pop(peak>={self.config.pop_min_peak:.2f}, "
                f"rms>={self.config.pop_min_rms:.3f})"
            )
        else:
            from keyless.platform.linux.hotkeys import EvdevHotkeyMonitor, resolve_hotkey_code

            self._ptt = EvdevHotkeyMonitor(
                hotkey_code=resolve_hotkey_code(self.config.ptt_hotkey),
                on_press=on_ptt_press,
                on_release=on_ptt_release,
            )
            devices = self._ptt.start()
            if devices == 0:
                self.console.print(
                    f"[yellow]Warning: no readable /dev/input/event* device has "
                    f"{self.config.ptt_hotkey}. Pop-click active, PTT hotkey unavailable.[/yellow]"
                )
            else:
                self.console.print(
                    f"PTT={self.config.ptt_hotkey} ({devices} device(s)) | "
                    f"Pop(peak>={self.config.pop_min_peak:.2f}, "
                    f"rms>={self.config.pop_min_rms:.3f})"
                )
        self._audio_svc.start()

    def stop(self) -> None:
        self._earcons.play(Earcon.START)  # mic disabled: the key-press sound
        if self._event_stop is not None:
            self._event_stop.set()
        if self._event_thread is not None and self._event_thread.is_alive():
            self._event_thread.join(timeout=1.0)
        if self._listener is not None:
            self._listener.stop()
        if self._speaker is not None:
            self._speaker.close()
        if self._stt is not None:
            self._stt.close()
        if self._ptt is not None:
            self._ptt.stop()
        if self._audio_svc is not None:
            self._audio_svc.stop()
        if self._vlm_provider is not None:
            self._vlm_provider.close()
        if self._d1 is not None:
            self._d1.close()
            self._d1 = None
        if self._native_hud is not None:
            self._native_hud.stop()
            self._native_hud = None
        if self._targeting is not None:
            self._targeting.close()
        if self._browser_runtime is not None:
            self._browser_runtime.shutdown()
        with self._click_lock:
            if self._click_hide_timer is not None:
                self._click_hide_timer.cancel()
                self._click_hide_timer = None
            if self._click_overlay is not None:
                try:
                    self._click_overlay.close()
                except Exception:
                    pass
                self._click_overlay = None


def build_voice_runtime(
    config: AppConfig,
    *,
    console: Console,
    hub: GazeHub,
    pointer: object,
    layout: DisplayLayout,
    bridge: BrowserBridge | None,
    recording: object | None,
    enable_vision: bool,
    dictate_unprefixed: bool,
) -> VoiceRuntime:
    return VoiceChain(
        config,
        console=console,
        hub=hub,
        pointer=pointer,
        layout=layout,
        bridge=bridge,
        recording=recording,
        enable_vision=enable_vision,
        dictate_unprefixed=dictate_unprefixed,
    )


__all__ = ["CaptionsGate", "VoiceChain", "VoiceDispatcher", "VoiceRuntime", "build_voice_runtime"]
