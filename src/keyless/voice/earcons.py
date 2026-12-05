"""Key-press earcons, synthesized at startup instead of shipped as audio files.

Modelled on the envelope and spectrum of a mechanical key: a short noise
transient over a few decaying wooden-body partials. ``START`` is the press
(bright tick, ~750 Hz body, a quieter bottom-out tick 160 ms later); ``STOP``
is the release (low falling thump, a very bright tick, a lower body).
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from enum import Enum

import numpy as np

logger = logging.getLogger(__name__)

SAMPLE_RATE = 48_000
_SEED = 7  # fixed noise so every render is byte-identical


class Earcon(Enum):
    START = "start"
    STOP = "stop"


def _time(seconds: float) -> np.ndarray:
    return np.arange(int(seconds * SAMPLE_RATE)) / SAMPLE_RATE


def _envelope(t: np.ndarray, at: float, attack: float, decay: float) -> np.ndarray:
    """Zero before ``at``; linear-ish rise over ``attack``; exponential decay with time constant ``decay``."""
    local = t - at
    rise = 1.0 - np.exp(-np.clip(local, 0.0, None) / attack)
    return np.where(local >= 0.0, rise * np.exp(-np.clip(local, 0.0, None) / decay), 0.0)


def _highpass(signal: np.ndarray, cutoff_hz: float, passes: int = 1) -> np.ndarray:
    alpha = 1.0 / (1.0 + 2.0 * np.pi * cutoff_hz / SAMPLE_RATE)
    out = signal
    for _ in range(passes):
        filtered = np.empty_like(out)
        prev_in = prev_out = 0.0
        for i, value in enumerate(out):
            prev_out = alpha * (prev_out + value - prev_in)
            prev_in = value
            filtered[i] = prev_out
        out = filtered
    return out


def _lowpass(signal: np.ndarray, cutoff_hz: float) -> np.ndarray:
    dt = 1.0 / SAMPLE_RATE
    alpha = dt / (dt + 1.0 / (2.0 * np.pi * cutoff_hz))
    out = np.empty_like(signal)
    acc = 0.0
    for i, value in enumerate(signal):
        acc += alpha * (value - acc)
        out[i] = acc
    return out


def _body(t: np.ndarray, at: float, partials: tuple[tuple[float, float], ...], decay: float) -> np.ndarray:
    """Damped partials; higher partials die faster, as in a struck plate."""
    base = partials[0][0]
    out = np.zeros_like(t)
    for freq, amp in partials:
        tau = decay / np.sqrt(freq / base)
        out += amp * np.sin(2 * np.pi * freq * (t - at)) * _envelope(t, at, 0.0015, tau)
    return out


def _press(rng: np.random.Generator) -> np.ndarray:
    t = _time(0.27)
    noise = rng.standard_normal(t.size)
    tick = _highpass(noise, 3_500.0) * _envelope(t, 0.006, 0.0008, 0.006)
    hiss = _lowpass(_highpass(noise[::-1], 2_500.0), 6_000.0) * _envelope(t, 0.008, 0.002, 0.03)
    body = _body(t, 0.008, ((750.0, 1.0), (1_150.0, 0.38), (1_550.0, 0.26)), 0.02)
    bottom_tick = _highpass(noise, 4_000.0) * _envelope(t, 0.162, 0.0005, 0.004)
    bottom_body = _body(t, 0.163, ((850.0, 1.0), (1_300.0, 0.3)), 0.01)
    return 0.5 * tick + 0.08 * hiss + body + 0.07 * bottom_tick + 0.1 * bottom_body


def _release(rng: np.random.Generator) -> np.ndarray:
    t = _time(0.43)
    onset = 0.02
    local = np.clip(t - onset, 0.0, None)
    glide = 110.0 + 110.0 * np.exp(-local / 0.015)
    thump = np.sin(2 * np.pi * np.cumsum(glide) / SAMPLE_RATE) * _envelope(t, onset, 0.003, 0.015)
    noise = rng.standard_normal(t.size)
    tick = _highpass(noise, 8_000.0, passes=2) * _envelope(t, onset + 0.004, 0.0006, 0.006)
    body = _body(t, onset + 0.006, ((600.0, 0.5), (900.0, 0.35), (1_300.0, 0.3)), 0.014)
    tail = _lowpass(noise[::-1], 1_500.0) * _envelope(t, onset + 0.03, 0.01, 0.12)
    rustle = _highpass(noise[::2].repeat(2)[: t.size], 3_000.0) * _envelope(t, 0.0, 0.006, 0.02)
    return 0.35 * thump + 2.4 * tick + body + 0.04 * tail + 0.06 * rustle


_PEAK = {Earcon.START: 0.78, Earcon.STOP: 0.6}


def render(kind: Earcon) -> np.ndarray:
    """Mono float32 samples at ``SAMPLE_RATE``; deterministic for a given kind."""
    rng = np.random.default_rng(_SEED)
    raw = _press(rng) if kind is Earcon.START else _release(rng)
    fade = np.minimum(1.0, (raw.size - np.arange(raw.size)) / (0.01 * SAMPLE_RATE))
    shaped = raw * fade
    return (shaped / np.max(np.abs(shaped)) * _PEAK[kind]).astype(np.float32)


Player = Callable[[np.ndarray, int], None]


class _OpenStreamPlayer:
    """One output stream kept open for the process lifetime.

    ``sd.play`` opens the device on every call (tens to hundreds of ms on macOS);
    here a trigger only swaps a pointer the audio callback reads, so latency is
    one audio block.
    """

    def __init__(self) -> None:
        self._stream = None
        self._lock = threading.Lock()
        self._samples = np.zeros(0, dtype=np.float32)
        self._pos = 0

    def _callback(self, outdata, frames, _time, _status) -> None:  # type: ignore[no-untyped-def]
        samples, pos = self._samples, self._pos
        chunk = samples[pos : pos + frames]
        outdata[: chunk.size, 0] = chunk
        outdata[chunk.size :, 0] = 0.0
        self._pos = pos + frames

    def _open(self) -> None:
        import sounddevice as sd

        self._stream = sd.OutputStream(
            samplerate=SAMPLE_RATE, channels=1, dtype="float32", latency="low",
            callback=self._callback,
        )
        self._stream.start()

    def __call__(self, samples: np.ndarray, rate: int) -> None:
        with self._lock:
            if self._stream is None:
                self._open()
            self._samples, self._pos = samples, 0


class Earcons:
    """Plays earcons from the engine process. Rendering happens once, off the caller's thread."""

    def __init__(
        self,
        *,
        enabled: Callable[[], bool],
        volume: float = 0.5,
        player: Player | None = None,
    ) -> None:
        self._enabled = enabled
        self._volume = max(0.0, min(1.0, volume))
        self._player = player or _OpenStreamPlayer()
        self._enabled_at = float("-inf")
        self._enabled_now = False
        self._cache: dict[Earcon, np.ndarray] = {}
        self._lock = threading.Lock()

    def _samples(self, kind: Earcon) -> np.ndarray:
        with self._lock:
            if kind not in self._cache:
                self._cache[kind] = render(kind) * self._volume
            return self._cache[kind]

    def prerender(self) -> None:
        for kind in Earcon:
            self._samples(kind)
        if isinstance(self._player, _OpenStreamPlayer):
            try:
                self._player(np.zeros(1, dtype=np.float32), SAMPLE_RATE)  # open the device now
            except Exception as exc:
                logger.debug("earcon device not opened: %s", exc)

    def _is_enabled(self) -> bool:
        now = time.monotonic()
        if now - self._enabled_at >= 1.0:  # the setting is a file read; not on the hot path
            self._enabled_at = now
            self._enabled_now = bool(self._enabled())
        return self._enabled_now

    def play(self, kind: Earcon) -> None:
        if not self._is_enabled():
            return
        try:
            self._player(self._samples(kind), SAMPLE_RATE)
        except Exception as exc:  # an unavailable output device must never break voice input
            logger.debug("earcon %s not played: %s", kind.value, exc)
