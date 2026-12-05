"""Acoustic lip-pop / tongue-click detectors for the voice listener."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class PopEvalResult:
    """Telemetry from evaluating one 16ms audio chunk."""

    triggered: bool
    rejected_plosive: bool
    rms: float
    peak: float
    crest: float
    noise_floor: float
    muted: bool


class PopTriggerStateMachine:
    """Detects crisp lip-pops/tongue-clicks with pre/post silence gates & PTT mute lock.

    Guards against false positives from:
    - Spoken plosives ("p", "t", "k"): rejected by 32ms trailing-silence verification.
    - 1-sample electrical ticks / distant keyboard taps: rejected by `min_rms` energy floor.
    - Ongoing speech / rustling: rejected by `pre_rms` quietness requirement before the spike.
    """

    def __init__(
        self,
        sample_rate: int = 16000,
        chunk_samples: int = 256,
        min_peak: float = 0.25,
        min_rms: float = 0.032,
        peak_over_floor_ratio: float = 18.0,
        rms_over_floor_ratio: float = 5.0,
        min_crest: float = 2.85,
        trailing_chunks_required: int = 2,
        trailing_decay_ratio: float = 0.22,
        cooldown_ms: float = 320.0,
    ) -> None:
        self.sample_rate = int(sample_rate)
        self.chunk_samples = int(chunk_samples)
        self.min_peak = float(min_peak)
        self.min_rms = float(min_rms)
        self.peak_over_floor_ratio = float(peak_over_floor_ratio)
        self.rms_over_floor_ratio = float(rms_over_floor_ratio)
        self.min_crest = float(min_crest)
        self.trailing_chunks_required = int(trailing_chunks_required)
        self.trailing_decay_ratio = float(trailing_decay_ratio)
        chunk_ms = 1000.0 * self.chunk_samples / self.sample_rate
        self.cooldown_chunks = max(1, int(round(cooldown_ms / chunk_ms)))

        self._muted = False
        self._prev_sample = 0.0
        self._prev_chunk_rms = 0.0
        self._noise_floor = 0.005
        self._cooldown_left = 0

        self._pending_spike_rms: float | None = None
        self._trailing_rms: list[float] = []

        self.total_triggers = 0
        self.total_rejected_plosives = 0

    @property
    def muted(self) -> bool:
        return self._muted

    def set_muted(self, muted: bool) -> None:
        """Enable or disable the push-to-talk / STT mute lock."""
        self._muted = bool(muted)
        if self._muted:
            self._pending_spike_rms = None
            self._trailing_rms.clear()

    def _highpass(self, chunk: np.ndarray) -> np.ndarray:
        arr = np.asarray(chunk, dtype=np.float32).reshape(-1)
        if arr.size == 0:
            return arr
        out = np.empty_like(arr)
        out[0] = arr[0] - 0.85 * self._prev_sample
        if arr.size > 1:
            out[1:] = arr[1:] - 0.85 * arr[:-1]
        self._prev_sample = float(arr[-1])
        return out

    def process_chunk(self, pcm_chunk: np.ndarray) -> PopEvalResult:
        """Process one audio block and return whether a pop click was confirmed."""
        hp = self._highpass(pcm_chunk)
        if hp.size == 0:
            return PopEvalResult(False, False, 0.0, 0.0, 0.0, self._noise_floor, self._muted)

        rms = float(np.sqrt(np.mean(hp * hp)))
        peak = float(np.max(np.abs(hp)))
        crest = peak / max(rms, 1e-6)
        pre_rms = self._prev_chunk_rms
        self._prev_chunk_rms = rms

        if self._muted:
            return PopEvalResult(False, False, rms, peak, crest, self._noise_floor, True)

        if self._cooldown_left > 0:
            self._cooldown_left -= 1
            if self._cooldown_left == 0 and rms < self._noise_floor * 3.0:
                self._noise_floor = max(0.002, 0.94 * self._noise_floor + 0.06 * rms)
            return PopEvalResult(False, False, rms, peak, crest, self._noise_floor, False)

        # Verify 32ms trailing silence after a candidate transient.
        if self._pending_spike_rms is not None:
            self._trailing_rms.append(rms)
            if len(self._trailing_rms) < self.trailing_chunks_required:
                return PopEvalResult(False, False, rms, peak, crest, self._noise_floor, False)

            max_trail = max(self._trailing_rms)
            silence_limit = max(
                self._noise_floor * 4.0,
                self._pending_spike_rms * self.trailing_decay_ratio,
            )
            self._pending_spike_rms = None
            self._trailing_rms.clear()

            if max_trail <= silence_limit:
                self.total_triggers += 1
                self._cooldown_left = self.cooldown_chunks
                return PopEvalResult(True, False, rms, peak, crest, self._noise_floor, False)

            self.total_rejected_plosives += 1
            self._cooldown_left = max(3, self.cooldown_chunks // 3)
            return PopEvalResult(False, True, rms, peak, crest, self._noise_floor, False)

        # Idle state: require quietness right before the spike + sufficient peak, RMS, and crest
        peak_thresh = max(self.min_peak, self._noise_floor * self.peak_over_floor_ratio)
        rms_thresh = max(self.min_rms, self._noise_floor * self.rms_over_floor_ratio)
        pre_quiet_limit = max(0.020, self._noise_floor * 4.0)

        if (
            peak >= peak_thresh
            and rms >= rms_thresh
            and crest >= self.min_crest
            and pre_rms <= pre_quiet_limit
        ):
            self._pending_spike_rms = rms
            self._trailing_rms.clear()
            return PopEvalResult(False, False, rms, peak, crest, self._noise_floor, False)

        if rms < self._noise_floor * 4.0:
            self._noise_floor = max(0.002, 0.96 * self._noise_floor + 0.04 * rms)

        return PopEvalResult(False, False, rms, peak, crest, self._noise_floor, False)


class SpeechVetoedPopDetector:
    """High-precision lip-pop / tongue-click detector with a 75ms speech veto.

    A candidate pop is only emitted if:
    1. Preceded by >= 32ms of quiet background floor.
    2. Peak impulse duration is narrow (3..140 samples) with high crest factor.
    3. Bandpass energy (650Hz..3600Hz) dominates low-frequency (360Hz) desk thuds.
    4. Followed by >= 75ms (2+ quiet frames) of silence, which vetoes spoken
       plosives such as the "c" in "click" or "p" in "press".
    """

    def __init__(
        self,
        enabled: bool = True,
        min_peak_amp: float = 0.14,
        snr_ratio: float = 9.5,
        cooldown_sec: float = 0.38,
        sample_rate: int = 16000,
    ) -> None:
        self.enabled = enabled
        self.min_peak_amp = float(min_peak_amp)
        self.snr_ratio = float(snr_ratio)
        self.cooldown_sec = float(cooldown_sec)
        self.sample_rate = int(sample_rate)

        self._noise_rms = 0.006
        self._quiet_frames = 0
        self._pending_pop_ts: float | None = None
        self._post_quiet_frames = 0
        self._last_fire_ts = 0.0

    def cancel_pending(self) -> None:
        """Cancel a pending pop as soon as continuous speech is detected."""
        self._pending_pop_ts = None
        self._post_quiet_frames = 0

    def process_frame(self, samples: np.ndarray, now: float, is_speech_active: bool) -> bool:
        if not self.enabled:
            return False

        rms = float(np.sqrt(np.mean(samples * samples) + 1e-12))
        peak = float(np.max(np.abs(samples)))

        if self._pending_pop_ts is not None:
            if is_speech_active or rms > max(0.022, self._noise_rms * 2.6):
                self._pending_pop_ts = None
                self._post_quiet_frames = 0
                return False

            self._post_quiet_frames += 1
            if self._post_quiet_frames >= 2:
                self._pending_pop_ts = None
                self._post_quiet_frames = 0
                self._last_fire_ts = now
                return True
            return False

        if rms < self._noise_rms * 2.2 and peak < self.min_peak_amp * 0.6:
            self._noise_rms = 0.96 * self._noise_rms + 0.04 * max(0.002, rms)
            self._quiet_frames = min(50, self._quiet_frames + 1)
            return False

        if (
            self._quiet_frames < 1
            or (now - self._last_fire_ts) < self.cooldown_sec
            or peak < self.min_peak_amp
            or (peak / max(1e-4, self._noise_rms)) < self.snr_ratio
        ):
            self._quiet_frames = 0
            return False

        above_half = int(np.sum(np.abs(samples) > (0.35 * peak)))
        if above_half < 3 or above_half > 140:
            self._quiet_frames = 0
            return False

        spec = np.abs(np.fft.rfft(samples))
        freqs = np.fft.rfftfreq(len(samples), d=1.0 / self.sample_rate)
        low_energy = float(np.sum(spec[(freqs >= 30) & (freqs < 360)] ** 2))
        mid_energy = float(np.sum(spec[(freqs >= 650) & (freqs <= 3600)] ** 2))
        if mid_energy < low_energy * 1.35:
            self._quiet_frames = 0
            return False

        tail_rms = float(np.sqrt(np.mean(samples[-160:] ** 2) + 1e-12))
        if tail_rms > peak * 0.35:
            self._quiet_frames = 0
            return False

        self._pending_pop_ts = now
        self._post_quiet_frames = 0
        self._quiet_frames = 0
        return False
