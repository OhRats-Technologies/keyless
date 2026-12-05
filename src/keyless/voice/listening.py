"""Explicit listening state machine for the always-on voice listener.

Every capture/endpoint/mute/sleep mode the listener can be in is a single
``ListenState``; ``ListenEvent`` transitions are data in ``TRANSITIONS`` and
anything not in the table raises :class:`IllegalTransition`.
"""

from __future__ import annotations

from enum import StrEnum


class ListenState(StrEnum):
    IDLE = "idle"
    ARMED = "armed"
    SLEEPING = "sleeping"
    CAPTURING = "capturing"
    CAPTURING_SLEEPING = "capturing_sleeping"
    TRANSCRIBING = "transcribing"
    TRANSCRIBING_SLEEPING = "transcribing_sleeping"
    MUTED_AWAKE = "muted_awake"
    MUTED_SLEEPING = "muted_sleeping"


class ListenEvent(StrEnum):
    START = "start"
    STOP = "stop"
    MUTE = "mute"
    UNMUTE = "unmute"
    SPEECH_ONSET = "speech_onset"
    SPEECH_CONTINUED = "speech_continued"
    SILENCE = "silence"
    ENDPOINT = "endpoint"
    TRANSCRIBED = "transcribed"
    SLEEP = "sleep"
    WAKE = "wake"
    POP = "pop"


class IllegalTransition(RuntimeError):
    def __init__(self, state: ListenState, event: ListenEvent) -> None:
        super().__init__(f"illegal listening transition: {state.value} + {event.value}")
        self.state = state
        self.event = event


TRANSITIONS: dict[ListenState, dict[ListenEvent, ListenState]] = {
    ListenState.IDLE: {
        ListenEvent.START: ListenState.ARMED,
        ListenEvent.STOP: ListenState.IDLE,
    },
    ListenState.ARMED: {
        ListenEvent.SPEECH_ONSET: ListenState.CAPTURING,
        ListenEvent.POP: ListenState.ARMED,
        ListenEvent.MUTE: ListenState.MUTED_AWAKE,
        ListenEvent.STOP: ListenState.IDLE,
    },
    ListenState.SLEEPING: {
        ListenEvent.SPEECH_ONSET: ListenState.CAPTURING_SLEEPING,
        ListenEvent.MUTE: ListenState.MUTED_SLEEPING,
        ListenEvent.STOP: ListenState.IDLE,
    },
    ListenState.CAPTURING: {
        ListenEvent.SPEECH_CONTINUED: ListenState.CAPTURING,
        ListenEvent.SILENCE: ListenState.CAPTURING,
        ListenEvent.ENDPOINT: ListenState.TRANSCRIBING,
        ListenEvent.MUTE: ListenState.MUTED_AWAKE,
        ListenEvent.STOP: ListenState.IDLE,
    },
    ListenState.CAPTURING_SLEEPING: {
        ListenEvent.SPEECH_CONTINUED: ListenState.CAPTURING_SLEEPING,
        ListenEvent.SILENCE: ListenState.CAPTURING_SLEEPING,
        ListenEvent.ENDPOINT: ListenState.TRANSCRIBING_SLEEPING,
        ListenEvent.MUTE: ListenState.MUTED_SLEEPING,
        ListenEvent.STOP: ListenState.IDLE,
    },
    ListenState.TRANSCRIBING: {
        ListenEvent.TRANSCRIBED: ListenState.ARMED,
        ListenEvent.SLEEP: ListenState.SLEEPING,
        ListenEvent.WAKE: ListenState.ARMED,
        ListenEvent.MUTE: ListenState.MUTED_AWAKE,
        ListenEvent.STOP: ListenState.IDLE,
    },
    ListenState.TRANSCRIBING_SLEEPING: {
        ListenEvent.TRANSCRIBED: ListenState.SLEEPING,
        ListenEvent.SLEEP: ListenState.SLEEPING,
        ListenEvent.WAKE: ListenState.ARMED,
        ListenEvent.MUTE: ListenState.MUTED_SLEEPING,
        ListenEvent.STOP: ListenState.IDLE,
    },
    ListenState.MUTED_AWAKE: {
        ListenEvent.MUTE: ListenState.MUTED_AWAKE,
        ListenEvent.UNMUTE: ListenState.ARMED,
        ListenEvent.STOP: ListenState.IDLE,
    },
    ListenState.MUTED_SLEEPING: {
        ListenEvent.MUTE: ListenState.MUTED_SLEEPING,
        ListenEvent.UNMUTE: ListenState.SLEEPING,
        ListenEvent.STOP: ListenState.IDLE,
    },
}

_MUTED_STATES = frozenset({ListenState.MUTED_AWAKE, ListenState.MUTED_SLEEPING})
_ASLEEP_STATES = frozenset(
    {
        ListenState.SLEEPING,
        ListenState.CAPTURING_SLEEPING,
        ListenState.TRANSCRIBING_SLEEPING,
        ListenState.MUTED_SLEEPING,
    }
)
_CAPTURING_STATES = frozenset({ListenState.CAPTURING, ListenState.CAPTURING_SLEEPING})
_ARMED_STATES = frozenset({ListenState.ARMED, ListenState.SLEEPING})


class ListenMachine:
    """Mutable holder over :data:`TRANSITIONS`; one event per step."""

    def __init__(self, state: ListenState = ListenState.IDLE) -> None:
        self.state = state

    @property
    def is_muted(self) -> bool:
        return self.state in _MUTED_STATES

    @property
    def is_asleep(self) -> bool:
        return self.state in _ASLEEP_STATES

    @property
    def is_capturing(self) -> bool:
        return self.state in _CAPTURING_STATES

    @property
    def is_armed(self) -> bool:
        return self.state in _ARMED_STATES

    def apply(self, event: ListenEvent) -> ListenState:
        try:
            next_state = TRANSITIONS[self.state][event]
        except KeyError:
            raise IllegalTransition(self.state, event) from None
        self.state = next_state
        return next_state
