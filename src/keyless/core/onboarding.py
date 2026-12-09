"""The onboarding step machine: one table, one persisted step.

``STEP_TABLE`` is the whole flow. Each row carries the copy the UI renders
and the step its primary action advances to, so adding a step is adding a row.
``transition`` is the only way a step changes.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Any

from keyless.config.paths import AppPaths, current_paths

STATE_VERSION = 2
_READABLE_VERSIONS = (1, 2)


class OnboardingStep(str, Enum):
    WELCOME = "welcome"
    MODE = "mode"
    PERMISSIONS = "permissions"
    AI = "ai"
    DONE = "done"


class OnboardingEvent(str, Enum):
    ADVANCE = "advance"
    BACK = "back"
    RESET = "reset"


class StepKind(str, Enum):
    INTRO = "intro"
    MODE = "mode"
    PERMISSIONS = "permissions"
    AI = "ai"
    DONE = "done"


@dataclass(frozen=True)
class StepSpec:
    step: OnboardingStep
    kind: StepKind
    title: str
    body: str
    primary: str
    next: OnboardingStep | None = None

    def as_dict(self) -> dict[str, str]:
        return {
            "id": self.step.value,
            "kind": self.kind.value,
            "title": self.title,
            "body": self.body,
            "primary": self.primary,
        }


STEP_TABLE: tuple[StepSpec, ...] = (
    StepSpec(
        step=OnboardingStep.WELCOME,
        kind=StepKind.INTRO,
        title="Welcome to Keyless",
        body="Control your computer hands-free with your voice, eyes, and AI. No keyboard or push-to-talk key required.",
        primary="Get started",
        next=OnboardingStep.MODE,
    ),
    StepSpec(
        step=OnboardingStep.MODE,
        kind=StepKind.MODE,
        title="How do you want to control it?",
        body="Every mode is 100% hands-free. You can switch anytime from Home.",
        primary="Continue",
        next=OnboardingStep.PERMISSIONS,
    ),
    StepSpec(
        step=OnboardingStep.PERMISSIONS,
        kind=StepKind.PERMISSIONS,
        title="System access",
        body="Your audio and camera stay on this device. Allow the permissions below so Keyless can click, type, and see.",
        primary="Continue",
        next=OnboardingStep.AI,
    ),
    StepSpec(
        step=OnboardingStep.AI,
        kind=StepKind.AI,
        title="Speech & AI engine",
        body="Keyless uses a private offline speech model and an AI provider to understand natural language on your screen.",
        primary="Continue",
        next=OnboardingStep.DONE,
    ),
    StepSpec(
        step=OnboardingStep.DONE,
        kind=StepKind.DONE,
        title="You're all set",
        body="Keyless is ready. Start hands-free control now and speak or look naturally.",
        primary="Start Keyless",
        next=None,
    ),
)

_ORDER: tuple[OnboardingStep, ...] = tuple(spec.step for spec in STEP_TABLE)
_BY_STEP: dict[OnboardingStep, StepSpec] = {spec.step: spec for spec in STEP_TABLE}

ONBOARDING_TRANSITIONS: dict[tuple[OnboardingStep, OnboardingEvent], OnboardingStep] = {
    (spec.step, OnboardingEvent.ADVANCE): spec.next or spec.step
    for spec in STEP_TABLE
}
for _index, _spec in enumerate(STEP_TABLE):
    ONBOARDING_TRANSITIONS[(_spec.step, OnboardingEvent.BACK)] = _ORDER[max(0, _index - 1)]
    ONBOARDING_TRANSITIONS[(_spec.step, OnboardingEvent.RESET)] = OnboardingStep.WELCOME


@dataclass(frozen=True)
class PermissionCopy:
    title: str
    detail: str


PERMISSION_COPY: dict[str, PermissionCopy] = {
    "camera": PermissionCopy("Camera", "Tracks eye gaze and blinks locally on your device."),
    "microphone": PermissionCopy("Microphone", "Listens for natural voice commands offline."),
    "accessibility": PermissionCopy("Accessibility", "Reads buttons and clicks or types for you."),
    "input_injection": PermissionCopy("Input control", "Lets Keyless send clicks, scrolls, and keystrokes."),
    "screen_capture": PermissionCopy("Screen reading", "Lets visual AI read unlabeled icons when needed."),
}


class IllegalOnboardingTransition(RuntimeError):
    def __init__(self, step: OnboardingStep, event: object) -> None:
        super().__init__(f"{step.value!r} does not accept {getattr(event, 'value', event)!r}")
        self.step = step
        self.event = event


def transition(step: OnboardingStep, event: OnboardingEvent) -> OnboardingStep:
    try:
        return ONBOARDING_TRANSITIONS[(step, event)]
    except KeyError:
        raise IllegalOnboardingTransition(step, event) from None


_LEGACY_STEP_MAP: dict[str, OnboardingStep] = {
    "welcome": OnboardingStep.WELCOME,
    "mode": OnboardingStep.MODE,
    "cameras": OnboardingStep.PERMISSIONS,
    "devices": OnboardingStep.PERMISSIONS,
    "permissions": OnboardingStep.PERMISSIONS,
    "stt": OnboardingStep.AI,
    "provider": OnboardingStep.AI,
    "ai": OnboardingStep.AI,
    "practice": OnboardingStep.DONE,
    "ready": OnboardingStep.DONE,
    "done": OnboardingStep.DONE,
}


@dataclass
class OnboardingState:
    step: OnboardingStep = OnboardingStep.WELCOME
    updated_at: str = ""

    @property
    def spec(self) -> StepSpec:
        return _BY_STEP[self.step]

    def as_dict(self) -> dict[str, Any]:
        index = _ORDER.index(self.step)
        return {
            "version": STATE_VERSION,
            "step": self.step.value,
            "completed": [step.value for step in _ORDER[:index]],
            "skipped": [],
            "unresolved": [],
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
        if not isinstance(payload, dict) or payload.get("version") not in _READABLE_VERSIONS:
            return OnboardingState()
        raw_step = str(payload.get("step", "welcome"))
        step = _LEGACY_STEP_MAP.get(raw_step, OnboardingStep.WELCOME)
        return OnboardingState(step=step, updated_at=str(payload.get("updated_at", "")))

    @property
    def step(self) -> OnboardingStep:
        return self.state.step

    @property
    def spec(self) -> StepSpec:
        return self.state.spec

    @property
    def is_complete(self) -> bool:
        return self.state.step is OnboardingStep.DONE

    def save(self) -> None:
        self.state.updated_at = datetime.now(timezone.utc).isoformat()
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        partial = self.state_path.with_name(self.state_path.name + ".partial")
        partial.write_text(json.dumps(self.state.as_dict(), indent=2) + "\n")
        os.replace(partial, self.state_path)

    def apply(self, event: OnboardingEvent) -> OnboardingStep:
        self.state.step = transition(self.state.step, event)
        self.save()
        return self.state.step

    def advance(self) -> OnboardingStep:
        return self.apply(OnboardingEvent.ADVANCE)

    def back(self) -> OnboardingStep:
        return self.apply(OnboardingEvent.BACK)

    def go_to(self, step: OnboardingStep) -> OnboardingStep:
        if step not in _BY_STEP:
            raise IllegalOnboardingTransition(self.state.step, step)
        self.state.step = step
        self.save()
        return self.state.step

    def reset(self) -> None:
        self.state = OnboardingState()
        self.save()
