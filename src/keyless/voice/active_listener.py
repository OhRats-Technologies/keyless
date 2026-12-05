"""Always-on VAD command listener driven by an explicit listening state machine.

``process_frame`` is the whole capture pipeline in one deterministic step: it
takes an audio frame and its timestamp, updates the state machine, and runs the
callbacks. The thread and the microphone live behind ``FrameSource`` so tests
can inject a clock and feed frames synchronously.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol

import numpy as np

from keyless.voice.listening import ListenEvent, ListenMachine, ListenState
from keyless.voice.pop_detector import SpeechVetoedPopDetector
from keyless.voice.wake_word import WakeGate
from keyless.voice.speech_gate import (
    _VALID_COMMAND_PREFIXES as _VALID_COMMAND_PREFIXES,  # re-exported for router tests
    TranscriptAction,
    classify_transcript,
    is_speech_frame,
    update_noise_floor,
)
from keyless.voice.stt.base import SttEngine

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000
BLOCK_SIZE = 512  # 32ms per audio frame at 16kHz

# The overlay polls every 60ms, so 100ms meter updates keep it moving without a
# file write per audio frame.
LEVEL_INTERVAL_S = 0.1

# Re-transcribe the in-progress utterance at this cadence, capped to the newest
# seconds so a long utterance cannot make live text progressively slower.
PARTIAL_INTERVAL_S = 0.6
MIN_PARTIAL_FRAMES = 12
MAX_PARTIAL_FRAMES = int(6.0 * SAMPLE_RATE / BLOCK_SIZE)

PRE_ROLL_FRAMES = 14  # 448ms, so the initial consonant is never clipped
MAX_SPEECH_FRAMES = int(8.0 * SAMPLE_RATE / BLOCK_SIZE)
MIN_UTTERANCE_SAMPLES = int(0.20 * SAMPLE_RATE)

ONSET_FRAMES = 2  # 64ms of speech confirms onset
SHORT_UTTERANCE_FRAMES = 35  # 1.1s
SHORT_ENDPOINT_SILENCE = 25  # 800ms, lets the user pause after a short command
LONG_ENDPOINT_SILENCE = 15  # 480ms once the utterance is clearly running

__all__ = [
    "ActiveVoiceListener",
    "BLOCK_SIZE",
    "FrameSource",
    "SAMPLE_RATE",
    "SoundDeviceFrameSource",
    "VoiceEvent",
]


@dataclass(frozen=True)
class VoiceEvent:
    """Emitted when a verified pop or voice command completes."""

    kind: str  # "pop_click" or "voice_command"
    transcript: str = ""
    confidence: float = 1.0
    speech_onset_ts: float = 0.0


class FrameSource(Protocol):
    """Microphone seam: pushes mono float32 frames into the listener."""

    def start(self, on_frame: Callable[[np.ndarray], None]) -> None: ...

    def stop(self) -> None: ...


class SoundDeviceFrameSource:
    def __init__(
        self,
        *,
        sample_rate: int = SAMPLE_RATE,
        block_size: int = BLOCK_SIZE,
        device: int | str | None = None,
    ) -> None:
        self.sample_rate = int(sample_rate)
        self.block_size = int(block_size)
        self.device = device
        self._stream: Any = None

    def start(self, on_frame: Callable[[np.ndarray], None]) -> None:
        import sounddevice as sd

        def _callback(
            indata: np.ndarray,
            _frames: int,
            _time_info: object,
            _status: Any,
        ) -> None:
            on_frame(indata[:, 0].copy())

        self._stream = sd.InputStream(
            samplerate=self.sample_rate,
            blocksize=self.block_size,
            channels=1,
            dtype="float32",
            device=self.device,
            latency="low",
            callback=_callback,
        )
        self._stream.start()

    def stop(self) -> None:
        if self._stream is not None:
            self._stream.stop()
            self._stream.close()
            self._stream = None


class ActiveVoiceListener:
    """Hands-free continuous VAD listener with a speech-onset gaze hook."""

    def __init__(
        self,
        on_speech_onset: Callable[[], None] | None = None,
        is_user_attending: Callable[[], bool] | None = None,
        enable_pop_click: bool = False,
        require_command_prefix: bool = True,
        wake_word: bool = False,
        on_wake: Callable[[], None] | None = None,
        audio_device: int | str | None = None,
        stt_engine: SttEngine | None = None,
        on_transcript: Callable[[str], None] | None = None,
        on_partial: Callable[[str], None] | None = None,
        on_level: Callable[[float], None] | None = None,
        captions_enabled: Callable[[], bool] | None = None,
        *,
        clock: Callable[[], float] | None = None,
        frame_source: FrameSource | None = None,
    ) -> None:
        if stt_engine is None:
            raise ValueError("ActiveVoiceListener requires an SttEngine.")
        self.on_speech_onset = on_speech_onset
        self.is_user_attending = is_user_attending
        self.require_command_prefix = require_command_prefix
        self.on_wake = on_wake
        self._wake = WakeGate(enabled=wake_word)
        self.on_transcript = on_transcript
        self.on_partial = on_partial
        self.on_level = on_level
        # Read per frame. Gates the live meter and provisional STT, which cost
        # CPU only while captions are on. None means always on.
        self.captions_enabled = captions_enabled
        self.audio_device = audio_device
        self.stt_engine = stt_engine
        self.device = getattr(stt_engine, "device", "custom")
        self.compute_type = getattr(stt_engine, "compute_type", "custom")

        self._clock = clock or time.monotonic
        self._frame_source = frame_source or SoundDeviceFrameSource(device=audio_device)
        self._machine = ListenMachine()
        self._pop_detector = SpeechVetoedPopDetector(
            enabled=enable_pop_click, sample_rate=SAMPLE_RATE
        )

        self._audio_q: queue.Queue[tuple[float, np.ndarray]] = queue.Queue(maxsize=256)
        self.events: queue.Queue[VoiceEvent] = queue.Queue()
        self._stop_event = threading.Event()
        self._worker_thread: threading.Thread | None = None
        self._muted = False

        self._pre_roll: deque[np.ndarray] = deque(maxlen=PRE_ROLL_FRAMES)
        self._speech_buf: list[np.ndarray] = []
        self._consecutive_speech = 0
        self._trailing_silence_frames = 0
        self._noise_floor = 0.005
        self._speech_onset_ts = 0.0
        self._last_partial_at = 0.0
        self._last_partial_text = ""
        self._last_level_at = 0.0

    @property
    def state(self) -> ListenState:
        return self._machine.state

    @property
    def sleeping(self) -> bool:
        return self._machine.is_asleep

    def start(self) -> None:
        self._stop_event.clear()
        if self._machine.state is ListenState.IDLE:
            self._machine.apply(ListenEvent.START)
        self._frame_source.start(self._on_audio)
        self._worker_thread = threading.Thread(
            target=self._process_loop,
            name="active-voice-listener",
            daemon=True,
        )
        self._worker_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._frame_source.stop()
        if self._worker_thread is not None and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=1.5)
        self._worker_thread = None
        self._machine.apply(ListenEvent.STOP)
        self.stt_engine.close()

    def set_muted(self, muted: bool) -> None:
        """Temporarily drop capture (for example while local TTS is speaking)."""
        self._muted = bool(muted)

    def _on_audio(self, samples: np.ndarray) -> None:
        try:
            self._audio_q.put_nowait((self._clock(), samples))
        except queue.Full:
            pass

    def _process_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                now, frame = self._audio_q.get(timeout=0.05)
            except queue.Empty:
                continue
            self.process_frame(now, frame)

    def _sync_mute(self) -> bool:
        if self._machine.state is ListenState.IDLE:
            return False
        if self._muted and not self._machine.is_muted:
            self._machine.apply(ListenEvent.MUTE)
            self._reset_capture()
        elif not self._muted and self._machine.is_muted:
            self._machine.apply(ListenEvent.UNMUTE)
        return self._machine.is_muted

    def _reset_capture(self) -> None:
        self._pre_roll.clear()
        self._speech_buf.clear()
        self._consecutive_speech = 0
        self._trailing_silence_frames = 0

    def process_frame(self, now: float, frame: np.ndarray) -> None:
        """Run one frame through the listener. Callable from tests without a device."""
        if self._machine.state is ListenState.IDLE:
            self._machine.apply(ListenEvent.START)
        if self._sync_mute():
            return

        rms = float(np.sqrt(np.mean(frame * frame) + 1e-12))
        captions_on = self.captions_enabled is None or self.captions_enabled()
        level_due = now - self._last_level_at >= LEVEL_INTERVAL_S
        if captions_on and self.on_level is not None and level_due:
            self._last_level_at = now
            self._safe_call(self.on_level, rms, message="Level callback failed")

        speech_like = is_speech_frame(frame, self._noise_floor, sample_rate=SAMPLE_RATE)
        if self._machine.is_armed and not speech_like:
            self._noise_floor = update_noise_floor(self._noise_floor, rms)

        if self._machine.state is ListenState.ARMED:
            if self._pop_detector.process_frame(frame, now, is_speech_active=speech_like):
                self._machine.apply(ListenEvent.POP)
                if self.is_user_attending is None or self.is_user_attending():
                    self.events.put(VoiceEvent(kind="pop_click", speech_onset_ts=now))
                return

        if self._machine.is_armed:
            self._capture_onset(now, frame, speech_like)
        elif self._machine.is_capturing:
            self._capture_frame(now, frame, speech_like, captions_on)

    def _capture_onset(self, now: float, frame: np.ndarray, speech_like: bool) -> None:
        self._pre_roll.append(frame)
        if not speech_like:
            self._consecutive_speech = 0
            return

        self._consecutive_speech += 1
        if self._consecutive_speech < ONSET_FRAMES:
            return
        if self.is_user_attending is not None and not self.is_user_attending():
            self._consecutive_speech = 0
            return

        was_asleep = self._machine.is_asleep
        self._machine.apply(ListenEvent.SPEECH_ONSET)
        self._speech_onset_ts = now
        self._trailing_silence_frames = 0
        self._last_partial_at = now
        self._last_partial_text = ""
        self._pop_detector.cancel_pending()
        self._speech_buf = list(self._pre_roll)

        if not was_asleep and self.on_speech_onset is not None:
            self._safe_call(self.on_speech_onset, message="on_speech_onset callback error")

    def _capture_frame(
        self, now: float, frame: np.ndarray, speech_like: bool, captions_on: bool
    ) -> None:
        self._speech_buf.append(frame)
        if speech_like:
            self._trailing_silence_frames = 0
            self._machine.apply(ListenEvent.SPEECH_CONTINUED)
        else:
            self._trailing_silence_frames += 1
            self._machine.apply(ListenEvent.SILENCE)

        if (
            self.on_partial is not None
            and captions_on
            and now - self._last_partial_at >= PARTIAL_INTERVAL_S
            and len(self._speech_buf) >= MIN_PARTIAL_FRAMES
        ):
            self._publish_partial(now)

        spoken_frames = len(self._speech_buf) - self._trailing_silence_frames
        required_silence = (
            SHORT_ENDPOINT_SILENCE
            if spoken_frames < SHORT_UTTERANCE_FRAMES
            else LONG_ENDPOINT_SILENCE
        )
        if (
            self._trailing_silence_frames >= required_silence
            or len(self._speech_buf) >= MAX_SPEECH_FRAMES
        ):
            self._endpoint()

    def _publish_partial(self, now: float) -> None:
        self._last_partial_at = now
        partial_audio = np.concatenate(self._speech_buf[-MAX_PARTIAL_FRAMES:], axis=0)
        try:
            partial_text = self.stt_engine.transcribe(partial_audio).strip()
        except Exception:
            partial_text = ""
        if partial_text and partial_text != self._last_partial_text:
            self._last_partial_text = partial_text
            self._safe_call(
                self.on_partial, partial_text, message="Partial transcript callback failed"
            )

    def _endpoint(self) -> None:
        audio = np.concatenate(self._speech_buf, axis=0)
        onset_ts = self._speech_onset_ts
        self._reset_capture()
        self._machine.apply(ListenEvent.ENDPOINT)
        if len(audio) >= MIN_UTTERANCE_SAMPLES:
            self._machine.apply(self._transcribe_and_filter(audio, onset_ts))
        else:
            self._machine.apply(ListenEvent.TRANSCRIBED)

    def _transcribe_and_filter(self, audio: np.ndarray, onset_ts: float) -> ListenEvent:
        """Transcribe one utterance and return the state event its text implies."""
        try:
            result = self.stt_engine.transcribe_detailed(audio)
        except Exception:
            logger.exception("Final transcription failed")
            return ListenEvent.TRANSCRIBED

        text = result.text
        if not text or result.no_speech_prob > 0.48 or result.avg_logprob < -0.85:
            return ListenEvent.TRANSCRIBED

        wake = self._wake.accept(text, self._clock())
        if wake.woke:
            self._safe_call(self.on_wake, message="Wake callback failed")
            logger.info("Wake word heard; listening for a command.")
        if not wake.accepted:
            return ListenEvent.TRANSCRIBED

        decision = classify_transcript(
            wake.text,
            sleeping=self._machine.is_asleep,
            require_command_prefix=self.require_command_prefix and not wake.freeform,
        )
        if decision.action is TranscriptAction.SILENCE:
            return ListenEvent.TRANSCRIBED

        # Captions mirror every accepted utterance, including ignore/sleep/wake.
        self._safe_call(self.on_transcript, text.strip(), message="Transcript callback failed")

        if decision.action is TranscriptAction.SLEEP:
            logger.info("Voice listener sleeping (say 'wake up' to resume).")
            return ListenEvent.SLEEP
        if decision.action is TranscriptAction.WAKE:
            logger.info("Voice listener awake and listening.")
            return ListenEvent.WAKE

        if decision.action is TranscriptAction.IGNORE:
            logger.debug("Voice ignored (not a command): %r", text)
            return ListenEvent.TRANSCRIBED

        self.events.put(
            VoiceEvent(
                kind="voice_command",
                transcript=text,
                confidence=result.confidence,
                speech_onset_ts=onset_ts,
            )
        )
        return ListenEvent.TRANSCRIBED

    @staticmethod
    def _safe_call(callback: Callable[..., None] | None, *args: Any, message: str) -> None:
        if callback is None:
            return
        try:
            callback(*args)
        except Exception:
            logger.debug(message, exc_info=True)

