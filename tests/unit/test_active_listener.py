"""Deterministic tests for the listening state machine and capture pipeline.

No threads, no microphone, no sleeps: ``process_frame`` is driven with a fake
clock and synthetic frames.
"""

from __future__ import annotations

from collections.abc import Callable

import pytest
from hypothesis import given
from hypothesis import strategies as st

import numpy as np

from keyless.voice.active_listener import (
    BLOCK_SIZE,
    SAMPLE_RATE,
    ActiveVoiceListener,
    _VALID_COMMAND_PREFIXES,
)
from keyless.voice.listening import (
    TRANSITIONS,
    IllegalTransition,
    ListenEvent,
    ListenMachine,
    ListenState,
)
from keyless.voice.speech_gate import (
    TranscriptAction,
    classify_transcript,
    clean_transcript,
    is_command,
    strip_fillers,
)
from keyless.voice.stt.base import SttResult

DT = BLOCK_SIZE / SAMPLE_RATE


class _NullSource:
    def start(self, on_frame: Callable[[np.ndarray], None]) -> None:
        self.on_frame = on_frame

    def stop(self) -> None:
        pass


class _StubStt:
    name = "stub"
    device = "cpu"
    compute_type = "int8"

    def __init__(self, final_text: str = "click send", partial_text: str = "click send") -> None:
        self.final_text = final_text
        self.partial_text = partial_text
        self.final_texts: list[str] = []
        self.partial_calls = 0
        self.final_calls = 0
        self.closed = False

    def transcribe(self, audio: np.ndarray) -> str:
        self.partial_calls += 1
        return self.partial_text

    def transcribe_detailed(self, audio: np.ndarray) -> SttResult:
        self.final_calls += 1
        text = self.final_texts.pop(0) if self.final_texts else self.final_text
        return SttResult(text=text, no_speech_prob=0.01, avg_logprob=-0.1)

    def status(self) -> None:
        raise AssertionError("status not used by the listener")

    def close(self) -> None:
        self.closed = True


def _quiet_frame(amp: float = 0.002, seed: int = 42) -> np.ndarray:
    return np.random.default_rng(seed).normal(0.0, amp, size=BLOCK_SIZE).astype(np.float32)


def _tone_frame(freq_hz: float = 950.0, amp: float = 0.14) -> np.ndarray:
    t = np.arange(BLOCK_SIZE, dtype=np.float32) / SAMPLE_RATE
    return (amp * np.sin(2.0 * np.pi * freq_hz * t)).astype(np.float32)


def _listener(stt: _StubStt, **kwargs: object) -> ActiveVoiceListener:
    return ActiveVoiceListener(
        stt_engine=stt,
        clock=lambda: 0.0,
        frame_source=_NullSource(),
        **kwargs,
    )


def _feed(
    listener: ActiveVoiceListener,
    frames: list[np.ndarray],
    *,
    now: float = 1.0,
) -> float:
    for frame in frames:
        listener.process_frame(now, frame)
        now += DT
    return now


# --------------------------------------------------------------------------
# Transition table, exhaustive
# --------------------------------------------------------------------------

_LEGAL: dict[ListenState, frozenset[ListenEvent]] = {
    ListenState.IDLE: frozenset({ListenEvent.START, ListenEvent.STOP}),
    ListenState.ARMED: frozenset(
        {
            ListenEvent.SPEECH_ONSET,
            ListenEvent.POP,
            ListenEvent.MUTE,
            ListenEvent.STOP,
        }
    ),
    ListenState.SLEEPING: frozenset(
        {ListenEvent.SPEECH_ONSET, ListenEvent.MUTE, ListenEvent.STOP}
    ),
    ListenState.CAPTURING: frozenset(
        {
            ListenEvent.SPEECH_CONTINUED,
            ListenEvent.SILENCE,
            ListenEvent.ENDPOINT,
            ListenEvent.MUTE,
            ListenEvent.STOP,
        }
    ),
    ListenState.CAPTURING_SLEEPING: frozenset(
        {
            ListenEvent.SPEECH_CONTINUED,
            ListenEvent.SILENCE,
            ListenEvent.ENDPOINT,
            ListenEvent.MUTE,
            ListenEvent.STOP,
        }
    ),
    ListenState.TRANSCRIBING: frozenset(
        {
            ListenEvent.TRANSCRIBED,
            ListenEvent.SLEEP,
            ListenEvent.WAKE,
            ListenEvent.MUTE,
            ListenEvent.STOP,
        }
    ),
    ListenState.TRANSCRIBING_SLEEPING: frozenset(
        {
            ListenEvent.TRANSCRIBED,
            ListenEvent.SLEEP,
            ListenEvent.WAKE,
            ListenEvent.MUTE,
            ListenEvent.STOP,
        }
    ),
    ListenState.MUTED_AWAKE: frozenset(
        {ListenEvent.MUTE, ListenEvent.UNMUTE, ListenEvent.STOP}
    ),
    ListenState.MUTED_SLEEPING: frozenset(
        {ListenEvent.MUTE, ListenEvent.UNMUTE, ListenEvent.STOP}
    ),
}


def test_transition_table_is_exhaustive_and_rejects_every_other_pair() -> None:
    assert set(TRANSITIONS) == set(ListenState)
    for state in ListenState:
        for event in ListenEvent:
            machine = ListenMachine(state)
            if event in _LEGAL[state]:
                assert machine.apply(event) is TRANSITIONS[state][event]
            else:
                with pytest.raises(IllegalTransition):
                    machine.apply(event)
                assert machine.state is state


def test_stop_is_legal_from_every_state_and_returns_to_idle() -> None:
    for state in ListenState:
        machine = ListenMachine(state)
        assert machine.apply(ListenEvent.STOP) is ListenState.IDLE


def test_mute_preserves_sleep_mode() -> None:
    for state in ListenState:
        if state in (ListenState.IDLE, ListenState.MUTED_AWAKE, ListenState.MUTED_SLEEPING):
            continue
        machine = ListenMachine(state)
        muted = machine.apply(ListenEvent.MUTE)
        sleeps = machine.is_asleep
        if sleeps:
            assert muted is ListenState.MUTED_SLEEPING
            assert machine.apply(ListenEvent.UNMUTE) is ListenState.SLEEPING
        else:
            assert muted is ListenState.MUTED_AWAKE
            assert machine.apply(ListenEvent.UNMUTE) is ListenState.ARMED


def test_capture_round_trips_back_to_the_mode_it_started_in() -> None:
    awake = ListenMachine(ListenState.ARMED)
    awake.apply(ListenEvent.SPEECH_ONSET)
    assert awake.state is ListenState.CAPTURING
    awake.apply(ListenEvent.ENDPOINT)
    assert awake.state is ListenState.TRANSCRIBING
    assert awake.apply(ListenEvent.TRANSCRIBED) is ListenState.ARMED

    asleep = ListenMachine(ListenState.SLEEPING)
    asleep.apply(ListenEvent.SPEECH_ONSET)
    assert asleep.state is ListenState.CAPTURING_SLEEPING
    asleep.apply(ListenEvent.ENDPOINT)
    assert asleep.state is ListenState.TRANSCRIBING_SLEEPING
    assert asleep.apply(ListenEvent.TRANSCRIBED) is ListenState.SLEEPING
    assert asleep.apply(ListenEvent.SPEECH_ONSET) is ListenState.CAPTURING_SLEEPING
    asleep.apply(ListenEvent.ENDPOINT)
    assert asleep.apply(ListenEvent.WAKE) is ListenState.ARMED

    assert ListenMachine(ListenState.TRANSCRIBING).apply(ListenEvent.SLEEP) is ListenState.SLEEPING


def _stop_then_start(machine: ListenMachine) -> None:
    machine.apply(ListenEvent.STOP)
    assert machine.state is ListenState.IDLE
    machine.apply(ListenEvent.START)
    assert machine.state is ListenState.ARMED


def _assert_invariants(machine: ListenMachine) -> None:
    assert isinstance(machine.state, ListenState)
    assert machine.is_muted == machine.state.value.startswith("muted")
    assert machine.is_capturing == machine.state.value.startswith("capturing")
    assert machine.is_asleep == machine.state.value.endswith("sleeping")
    if machine.is_muted or machine.is_capturing:
        assert not machine.is_armed or machine.is_capturing


def _replay(events: list[ListenEvent]) -> ListenMachine:
    machine = ListenMachine()
    for event in events:
        if event in TRANSITIONS[machine.state]:
            machine.apply(event)
    return machine


@given(st.lists(st.sampled_from(list(ListenEvent)), max_size=40))
def test_deterministic_simulation_keeps_invariants(events: list[ListenEvent]) -> None:
    machine = ListenMachine()
    for event in events:
        before = machine.state
        legal = event in TRANSITIONS[before]
        if legal:
            machine.apply(event)
        else:
            with pytest.raises(IllegalTransition):
                machine.apply(event)
            assert machine.state is before

    _assert_invariants(machine)
    assert _replay(events).state is machine.state
    _stop_then_start(machine)


# --------------------------------------------------------------------------
# Transcript gates
# --------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "sleeping", "require_prefix", "expected"),
    [
        ("", False, True, TranscriptAction.SILENCE),
        ("thank you", False, True, TranscriptAction.SILENCE),
        ("ok", False, True, TranscriptAction.SILENCE),
        ("go to sleep", False, True, TranscriptAction.SLEEP),
        ("stop listening", True, True, TranscriptAction.SLEEP),
        ("wake up", True, True, TranscriptAction.WAKE),
        ("hello there", True, True, TranscriptAction.IGNORE),
        ("hello there", False, True, TranscriptAction.IGNORE),
        ("click send", False, True, TranscriptAction.DISPATCH),
        ("please click send", False, True, TranscriptAction.DISPATCH),
        ("click-send", False, True, TranscriptAction.DISPATCH),
        ("open spotify", False, True, TranscriptAction.DISPATCH),
        ("what's the weather", False, True, TranscriptAction.DISPATCH),
        ("save icon", False, True, TranscriptAction.DISPATCH),
        ("frobnicate", False, False, TranscriptAction.DISPATCH),
        ("frobnicate", False, True, TranscriptAction.IGNORE),
    ],
)
def test_classify_transcript(
    text: str, sleeping: bool, require_prefix: bool, expected: TranscriptAction
) -> None:
    decision = classify_transcript(
        text, sleeping=sleeping, require_command_prefix=require_prefix
    )
    assert decision.action is expected
    if expected is TranscriptAction.DISPATCH:
        assert decision.text == text.strip()


def test_transcript_helpers() -> None:
    assert clean_transcript("  Re-Center.  ") == "recenter"
    assert strip_fillers("uh please click send") == "click send"
    assert is_command("click send")
    assert is_command("open my calendar app")
    assert not is_command("the sky is blue")
    assert "click" in _VALID_COMMAND_PREFIXES


# --------------------------------------------------------------------------
# Deterministic listener behaviour
# --------------------------------------------------------------------------


def test_endpoint_transcribes_and_returns_to_armed() -> None:
    stt = _StubStt()
    partials: list[str] = []
    listener = _listener(stt, on_partial=partials.append)

    now = _feed(listener, [_quiet_frame(seed=i) for i in range(3)])
    now = _feed(listener, [_tone_frame() for _ in range(40)], now=now)
    assert listener.state is ListenState.CAPTURING
    now = _feed(listener, [_quiet_frame(seed=100 + i) for i in range(20)], now=now)

    assert listener.state is ListenState.ARMED
    assert stt.final_calls == 1
    assert partials == ["click send"]
    event = listener.events.get_nowait()
    assert event.kind == "voice_command"
    assert event.transcript == "click send"


def test_sleep_and_wake_via_transcripts() -> None:
    stt = _StubStt()
    stt.final_texts = ["go to sleep", "wake up"]
    onsets: list[float] = []
    listener = _listener(stt, on_speech_onset=lambda: onsets.append(1.0))

    _feed(listener, [_tone_frame() for _ in range(40)])
    _feed(listener, [_quiet_frame(seed=i) for i in range(20)])
    assert listener.state is ListenState.SLEEPING
    assert listener.sleeping is True
    assert onsets == [1.0]

    # While asleep, onset must not trigger the gaze pre-warm hook.
    _feed(listener, [_tone_frame() for _ in range(40)])
    _feed(listener, [_quiet_frame(seed=i) for i in range(20)])
    assert listener.state is ListenState.ARMED
    assert onsets == [1.0]


def test_mute_drops_the_in_flight_utterance_and_resumes() -> None:
    stt = _StubStt()
    listener = _listener(stt)

    _feed(listener, [_tone_frame() for _ in range(5)])
    assert listener.state is ListenState.CAPTURING
    listener.set_muted(True)
    listener.process_frame(10.0, _tone_frame())
    assert listener.state is ListenState.MUTED_AWAKE
    assert listener._speech_buf == []

    listener.set_muted(False)
    listener.process_frame(11.0, _quiet_frame())
    assert listener.state is ListenState.ARMED
    assert listener.events.empty()
    assert stt.final_calls == 0


def test_mute_while_sleeping_returns_to_sleeping() -> None:
    stt = _StubStt()
    listener = _listener(stt)
    listener._machine = ListenMachine(ListenState.SLEEPING)
    assert listener.state is ListenState.SLEEPING

    listener.set_muted(True)
    listener.process_frame(1.0, _quiet_frame())
    assert listener.state is ListenState.MUTED_SLEEPING
    listener.set_muted(False)
    listener.process_frame(2.0, _quiet_frame())
    assert listener.state is ListenState.SLEEPING


def test_captions_gate_controls_meter_and_partials() -> None:
    stt = _StubStt()
    gate = {"on": False}
    levels: list[float] = []
    partials: list[str] = []
    listener = _listener(
        stt,
        on_level=levels.append,
        on_partial=partials.append,
        captions_enabled=lambda: gate["on"],
    )

    _feed(listener, [_tone_frame() for _ in range(40)])
    assert levels == []
    assert partials == []

    gate["on"] = True
    _feed(listener, [_tone_frame() for _ in range(40)], now=10.0)
    assert levels and all(level > 0.0 for level in levels)
    assert partials == ["click send"]


def test_injected_clock_stamps_incoming_frames() -> None:
    source = _NullSource()
    stt = _StubStt()
    listener = ActiveVoiceListener(stt_engine=stt, clock=lambda: 42.0, frame_source=source)
    source.start(listener._on_audio)
    source.on_frame(_quiet_frame())
    now, frame = listener._audio_q.get_nowait()
    assert now == 42.0
    assert frame.shape == (BLOCK_SIZE,)


def test_stop_closes_the_engine_and_returns_to_idle() -> None:
    stt = _StubStt()
    listener = _listener(stt)
    listener.start()
    listener.stop()
    assert listener.state is ListenState.IDLE
    assert stt.closed is True
