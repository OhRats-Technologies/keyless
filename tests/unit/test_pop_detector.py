"""Acoustic pop detector: transient trigger and rejection behaviour."""

from __future__ import annotations

import numpy as np

from keyless.audio.pop_detector import PopTriggerStateMachine


def _quiet_chunk(n: int = 256, amp: float = 0.002) -> np.ndarray:
    rng = np.random.default_rng(1)
    return rng.normal(0.0, amp, size=n).astype(np.float32)


def test_pop_detector_triggers_on_isolated_lip_pop() -> None:
    pop = PopTriggerStateMachine(sample_rate=16000, chunk_samples=256)
    for _ in range(10):
        assert not pop.process_chunk(_quiet_chunk()).triggered

    impulse = _quiet_chunk()
    impulse[100:124] = np.array([0.45 * ((-1) ** i) for i in range(24)], dtype=np.float32)
    assert not pop.process_chunk(impulse).triggered
    assert not pop.process_chunk(_quiet_chunk()).triggered
    res = pop.process_chunk(_quiet_chunk())
    assert res.triggered
    assert pop.total_triggers == 1


def test_pop_detector_rejects_spoken_plosive_followed_by_vowel() -> None:
    pop = PopTriggerStateMachine(sample_rate=16000, chunk_samples=256)
    for _ in range(10):
        pop.process_chunk(_quiet_chunk())

    burst = _quiet_chunk()
    burst[180:204] = np.array([0.40 * ((-1) ** i) for i in range(24)], dtype=np.float32)
    t = np.arange(256, dtype=np.float32)
    vowel = (0.18 * np.sin(2.0 * np.pi * 1400.0 * t / 16000.0)).astype(np.float32)

    assert not pop.process_chunk(burst).triggered
    assert not pop.process_chunk(vowel).triggered
    res = pop.process_chunk(vowel)
    assert not res.triggered
    assert res.rejected_plosive
    assert pop.total_triggers == 0
    assert pop.total_rejected_plosives == 1


def test_pop_detector_rejects_electrical_tick_and_mid_speech_spike() -> None:
    pop = PopTriggerStateMachine(sample_rate=16000, chunk_samples=256)
    for _ in range(10):
        pop.process_chunk(_quiet_chunk())

    tick = _quiet_chunk()
    tick[50] = 0.28
    for chunk in (tick, _quiet_chunk(), _quiet_chunk()):
        assert not pop.process_chunk(chunk).triggered
    assert pop.total_triggers == 0

    speech_chunk = _quiet_chunk(amp=0.05)
    impulse = _quiet_chunk()
    impulse[100:124] = np.array([0.45 * ((-1) ** i) for i in range(24)], dtype=np.float32)
    pop.process_chunk(speech_chunk)
    assert not pop.process_chunk(impulse).triggered
    assert not pop.process_chunk(_quiet_chunk()).triggered
    assert not pop.process_chunk(_quiet_chunk()).triggered
    assert pop.total_triggers == 0


def test_pop_detector_respects_ptt_mute_lock() -> None:
    pop = PopTriggerStateMachine()
    pop.set_muted(True)
    impulse = _quiet_chunk()
    impulse[50:80] = 0.5
    assert not pop.process_chunk(impulse).triggered
    assert not pop.process_chunk(_quiet_chunk()).triggered
    assert not pop.process_chunk(_quiet_chunk()).triggered
    assert pop.total_triggers == 0
