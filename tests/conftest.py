"""Shared deterministic test seams.

Nothing here is `autouse`: tests opt in by requesting a fixture, so adding this
file cannot change the timing or randomness of the existing suite.
"""

from __future__ import annotations

import random

import pytest

DEFAULT_SEED = 0

__all__ = ["DEFAULT_SEED", "FakeClock"]


class FakeClock:
    """Manually advanced clock for tests that would otherwise sleep.

    The same object plays the roles of `time.time`, `time.monotonic` and
    `time.sleep`, so a test injects one seam instead of monkeypatching `time`:

        clock = FakeClock(start=1_000.0)
        assert clock.now() == 1_000.0
        clock.sleep(2.5)  # returns immediately, advances time
        assert clock.monotonic() == 1_002.5

    Time never moves on its own and never moves backwards, so a failing test
    cannot become flaky because a step took longer on a loaded machine.
    """

    def __init__(self, start: float = 0.0) -> None:
        self._seconds = float(start)

    def now(self) -> float:
        return self._seconds

    def monotonic(self) -> float:
        return self._seconds

    def time(self) -> float:
        return self._seconds

    def advance(self, seconds: float) -> float:
        if seconds < 0:
            raise ValueError(f"cannot move a fake clock backwards: {seconds!r}")
        self._seconds += float(seconds)
        return self._seconds

    def sleep(self, seconds: float) -> None:
        self.advance(seconds)

    def set(self, when: float) -> None:
        if when < self._seconds:
            raise ValueError(f"cannot move a fake clock backwards: {when!r}")
        self._seconds = float(when)


def make_seeded_rng(seed: int = DEFAULT_SEED) -> random.Random:
    return random.Random(seed)


@pytest.fixture
def fake_clock() -> FakeClock:
    """A fresh clock at t=0 for one test."""
    return FakeClock()


@pytest.fixture
def seeded_rng() -> random.Random:
    """The same random stream for every test that requests it."""
    return random.Random(DEFAULT_SEED)
