"""Onboarding: exhaustive navigation table, resumability and legacy mapping."""

from __future__ import annotations

import itertools
import json
from pathlib import Path

import pytest

from keyless.core.onboarding import (
    ONBOARDING_TRANSITIONS,
    STEPS,
    IllegalOnboardingTransition,
    OnboardingEvent,
    OnboardingFlow,
    OnboardingState,
    OnboardingStep,
    next_step,
)


def _flow(tmp_path: Path) -> OnboardingFlow:
    return OnboardingFlow(state_path=tmp_path / "onboarding.json")


def test_transition_table_is_total() -> None:
    for step, event in itertools.product(STEPS, OnboardingEvent):
        assert (step, event) in ONBOARDING_TRANSITIONS, (step, event)
        assert next_step(step, event) in STEPS


def test_advance_walks_forward_and_saturates(tmp_path: Path) -> None:
    flow = _flow(tmp_path)
    for expected in (OnboardingStep.DEVICES, OnboardingStep.PERMISSIONS, OnboardingStep.READY):
        assert flow.advance() is expected
    assert flow.advance() is OnboardingStep.READY
    assert "ready" in flow.state.completed
    assert flow.is_complete


def test_back_walks_back_and_saturates(tmp_path: Path) -> None:
    flow = _flow(tmp_path)
    assert flow.back() is OnboardingStep.WELCOME
    flow.go_to(OnboardingStep.READY)
    assert flow.back() is OnboardingStep.PERMISSIONS
    assert flow.back() is OnboardingStep.DEVICES


@pytest.mark.parametrize("target", list(STEPS))
def test_go_to_reaches_every_step(tmp_path: Path, target: OnboardingStep) -> None:
    flow = _flow(tmp_path)
    assert flow.go_to(target) is target
    assert flow.step is target


def test_advance_marks_completion_and_skip(tmp_path: Path) -> None:
    flow = _flow(tmp_path)
    flow.advance(skipped=True)
    assert flow.state.skipped == ["welcome"]
    assert flow.state.completed == []
    flow.back()
    flow.advance()
    assert flow.state.completed == ["welcome"]
    assert json.loads(flow.state_path.read_text())["unresolved"] == []


def test_resume_maps_legacy_step_and_preserves_lists(tmp_path: Path) -> None:
    path = tmp_path / "onboarding.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "step": "calibration",
                "completed": ["welcome", "cameras"],
                "skipped": ["stt"],
                "unresolved": [],
                "updated_at": "then",
            }
        )
    )
    flow = OnboardingFlow(state_path=path)
    assert flow.step is OnboardingStep.PERMISSIONS
    assert flow.state.completed == ["welcome", "cameras"]
    assert flow.state.skipped == ["stt"]


def test_unknown_version_or_shape_resets(tmp_path: Path) -> None:
    path = tmp_path / "onboarding.json"
    path.write_text(json.dumps({"version": 99, "step": "ready"}))
    assert OnboardingFlow(state_path=path).state == OnboardingState()

    path.write_text(json.dumps(["not", "a", "mapping"]))
    assert OnboardingFlow(state_path=path).state == OnboardingState()

    path.write_text("{not json")
    assert OnboardingFlow(state_path=path).state == OnboardingState()


def test_reset_returns_to_welcome(tmp_path: Path) -> None:
    flow = _flow(tmp_path)
    flow.go_to(OnboardingStep.READY)
    flow.reset()
    assert flow.step is OnboardingStep.WELCOME
    assert flow.state.completed == []
    assert flow.state.skipped == []
    assert json.loads(flow.state_path.read_text())["step"] == "welcome"


def test_save_is_atomic_and_versioned(tmp_path: Path) -> None:
    flow = _flow(tmp_path)
    flow.advance()
    payload = json.loads(flow.state_path.read_text())
    assert payload["version"] == 1
    assert payload["step"] == "devices"
    assert not flow.state_path.with_name(flow.state_path.name + ".partial").exists()


def test_unknown_event_raises() -> None:
    with pytest.raises(IllegalOnboardingTransition):
        next_step(OnboardingStep.WELCOME, "teleport")  # type: ignore[arg-type]
