"""Resumable onboarding state machine.

Four steps: Welcome -> Devices -> Permissions -> Ready. Navigation is a
transition table (:data:`ONBOARDING_TRANSITIONS`) so every (step, event) pair is
enumerated in ``tests/unit/test_onboarding.py`` instead of being buried in
``min``/``max`` arithmetic. Legacy step names saved by older versions map onto
the nearest step, and an unknown or obsolete payload resets to Welcome.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path

from keyless.config.paths import AppPaths, current_paths

STATE_VERSION = 1


class OnboardingStep(str, Enum):
    WELCOME = "welcome"
    DEVICES = "devices"
    PERMISSIONS = "permissions"
    READY = "ready"


class OnboardingEvent(str, Enum):
    ADVANCE = "advance"
    BACK = "back"
    RESET = "reset"
    GO_WELCOME = "go_welcome"
    GO_DEVICES = "go_devices"
    GO_PERMISSIONS = "go_permissions"
    GO_READY = "go_ready"


STEPS: tuple[OnboardingStep, ...] = (
    OnboardingStep.WELCOME,
    OnboardingStep.DEVICES,
    OnboardingStep.PERMISSIONS,
    OnboardingStep.READY,
)

_GO_EVENT: dict[OnboardingStep, OnboardingEvent] = {
    OnboardingStep.WELCOME: OnboardingEvent.GO_WELCOME,
    OnboardingStep.DEVICES: OnboardingEvent.GO_DEVICES,
    OnboardingStep.PERMISSIONS: OnboardingEvent.GO_PERMISSIONS,
    OnboardingStep.READY: OnboardingEvent.GO_READY,
}

ONBOARDING_TRANSITIONS: dict[tuple[OnboardingStep, OnboardingEvent], OnboardingStep] = {}
for _index, _step in enumerate(STEPS):
    ONBOARDING_TRANSITIONS[(_step, OnboardingEvent.ADVANCE)] = STEPS[
        min(len(STEPS) - 1, _index + 1)
    ]
    ONBOARDING_TRANSITIONS[(_step, OnboardingEvent.BACK)] = STEPS[max(0, _index - 1)]
    ONBOARDING_TRANSITIONS[(_step, OnboardingEvent.RESET)] = OnboardingStep.WELCOME
    for _target in STEPS:
        ONBOARDING_TRANSITIONS[(_step, _GO_EVENT[_target])] = _target


class IllegalOnboardingTransition(RuntimeError):
    def __init__(self, step: OnboardingStep, event: object) -> None:
        super().__init__(f"{step.value!r} does not accept {getattr(event, 'value', event)!r}")
        self.step = step
        self.event = event


def next_step(step: OnboardingStep, event: OnboardingEvent) -> OnboardingStep:
    try:
        return ONBOARDING_TRANSITIONS[(step, event)]
    except KeyError:
        raise IllegalOnboardingTransition(step, event) from None


_LEGACY_STEP_MAP: dict[str, OnboardingStep] = {
    "welcome": OnboardingStep.WELCOME,
    "cameras": OnboardingStep.DEVICES,
    "stt": OnboardingStep.DEVICES,
    "devices": OnboardingStep.DEVICES,
    "permissions": OnboardingStep.PERMISSIONS,
    "calibration": OnboardingStep.PERMISSIONS,
    "provider": OnboardingStep.READY,
    "practice": OnboardingStep.READY,
    "ready": OnboardingStep.READY,
}


@dataclass
class OnboardingState:
    step: OnboardingStep = OnboardingStep.WELCOME
    completed: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)
    unresolved: list[str] = field(default_factory=list)
    updated_at: str = ""

    def as_dict(self) -> dict[str, object]:
        return {
            "version": STATE_VERSION,
            "step": self.step.value,
            "completed": list(self.completed),
            "skipped": list(self.skipped),
            "unresolved": list(self.unresolved),
            "updated_at": self.updated_at,
        }


class OnboardingFlow:
    """Persist the current step so a crash or relaunch resumes in place."""

    def __init__(self, paths: AppPaths | None = None, state_path: Path | None = None) -> None:
        self.paths = paths or current_paths()
        self.state_path = state_path or self.paths.onboarding_path
        self.state = self._load()

    def _load(self) -> OnboardingState:
        if not self.state_path.exists():
            return OnboardingState()
        try:
            payload = json.loads(self.state_path.read_text())
        except (OSError, json.JSONDecodeError):
            return OnboardingState()
        if not isinstance(payload, dict) or payload.get("version") != STATE_VERSION:
            return OnboardingState()
        raw_step = str(payload.get("step", "welcome"))
        step = _LEGACY_STEP_MAP.get(raw_step, OnboardingStep.WELCOME)
        return OnboardingState(
            step=step,
            completed=[str(item) for item in payload.get("completed", [])],
            skipped=[str(item) for item in payload.get("skipped", [])],
            unresolved=[str(item) for item in payload.get("unresolved", [])],
            updated_at=str(payload.get("updated_at", "")),
        )

    @property
    def step(self) -> OnboardingStep:
        return self.state.step

    @property
    def is_complete(self) -> bool:
        return self.state.step is OnboardingStep.READY and "ready" in self.state.completed

    def save(self) -> None:
        self.state.updated_at = datetime.now(timezone.utc).isoformat()
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        partial = self.state_path.with_name(self.state_path.name + ".partial")
        partial.write_text(json.dumps(self.state.as_dict(), indent=2) + "\n")
        os.replace(partial, self.state_path)

    def _mark(self, step: OnboardingStep, *, skipped: bool) -> None:
        name = step.value
        if skipped:
            if name not in self.state.skipped:
                self.state.skipped.append(name)
        elif name not in self.state.completed:
            self.state.completed.append(name)

    def apply(self, event: OnboardingEvent, *, skipped: bool = False) -> OnboardingStep:
        current = self.state.step
        if event is OnboardingEvent.ADVANCE:
            self._mark(current, skipped=skipped)
        next_state = next_step(current, event)
        if next_state is not current:
            self.state.step = next_state
        self.save()
        return self.state.step

    def advance(self, *, skipped: bool = False) -> OnboardingStep:
        return self.apply(OnboardingEvent.ADVANCE, skipped=skipped)

    def back(self) -> OnboardingStep:
        return self.apply(OnboardingEvent.BACK)

    def go_to(self, step: OnboardingStep) -> OnboardingStep:
        return self.apply(_GO_EVENT[step])

    def reset(self) -> None:
        self.state = OnboardingState()
        self.save()
