"""The onboarding flow is one chain, and every row the web UI renders is complete."""

from keyless.core.onboarding import (
    ONBOARDING_TRANSITIONS,
    STEP_TABLE,
    OnboardingEvent,
    OnboardingStep,
    transition,
)


def test_step_table_is_one_chain_with_renderable_rows() -> None:
    steps = [spec.step for spec in STEP_TABLE]
    assert steps[0] is OnboardingStep.WELCOME
    assert steps[-1] is OnboardingStep.DONE
    assert len(set(steps)) == len(steps)
    assert len(ONBOARDING_TRANSITIONS) == len(steps) * len(OnboardingEvent)
    for index, spec in enumerate(STEP_TABLE):
        assert spec.title and spec.body and spec.primary
        assert "calibrat" not in f"{spec.title} {spec.body} {spec.primary}".lower()
        if spec.next is None:
            assert transition(spec.step, OnboardingEvent.ADVANCE) is spec.step
        else:
            assert transition(spec.step, OnboardingEvent.ADVANCE) is spec.next
            assert steps.index(spec.next) == index + 1
        assert transition(spec.step, OnboardingEvent.BACK) is steps[max(0, index - 1)]
        assert transition(spec.step, OnboardingEvent.RESET) is OnboardingStep.WELCOME
