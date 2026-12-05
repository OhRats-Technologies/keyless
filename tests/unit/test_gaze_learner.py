"""Gated click learner: the label gate is a probability, and every update is reversible."""

from __future__ import annotations

import numpy as np
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from keyless.gaze.learner import GazeLearner, inlier_weight


@given(
    residual=st.floats(min_value=-2.0, max_value=2.0),
    variance=st.floats(min_value=1e-6, max_value=1.0),
    area_sr=st.floats(min_value=1e-4, max_value=10.0),
)
@settings(max_examples=200, deadline=None)
def test_gate_is_a_probability(
    residual: float, variance: float, area_sr: float
) -> None:
    w = inlier_weight(np.array([residual, 0.0]), variance, area_sr)
    assert 0.0 <= w <= 1.0


@given(
    s=st.floats(min_value=1e-6, max_value=1.0),
    area_sr=st.floats(min_value=1e-4, max_value=10.0),
)
@settings(max_examples=100, deadline=None)
def test_gate_falls_with_distance(s: float, area_sr: float) -> None:
    residuals = [0.0, 0.02, 0.05, 0.1, 0.3]
    ws = [inlier_weight(np.array([r, 0.0]), s, area_sr) for r in residuals]
    assert ws == sorted(ws, reverse=True)


def test_learner_undo_restores_exact_state() -> None:
    learner = GazeLearner(M0=np.zeros((3, 2)), P0=np.eye(3))
    learner.observe(np.array([0.1, 0.2]), (0.05, 0.01), area_sr=0.4, t=0.0)
    after_first = learner.M.copy()
    learner.observe(np.array([-0.1, 0.0]), (-0.04, 0.0), area_sr=0.4, t=1.0)
    learner.undo_last()
    np.testing.assert_allclose(learner.M, after_first)


def test_learner_rejects_a_wrong_dimension() -> None:
    learner = GazeLearner(M0=np.zeros((3, 2)), P0=np.eye(3))
    with pytest.raises(ValueError):
        learner.observe(np.array([0.1]), (0.0, 0.0), area_sr=0.4, t=0.0)
