"""Single source of the current gaze point shared by routing and targeting."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np


class GazeTracker:
    def __init__(
        self,
        gaze_provider: Callable[[], tuple[float, float] | None] | None,
        gaze_state_provider: Callable[
            [], tuple[float, float, np.ndarray | None] | None
        ]
        | None,
        fallback_xy: tuple[float, float] = (960.0, 540.0),
    ) -> None:
        self.gaze_provider = gaze_provider
        self.gaze_state_provider = gaze_state_provider
        self.fallback_xy = fallback_xy

    @property
    def has_live_gaze(self) -> bool:
        return self.gaze_state_provider is not None or self.gaze_provider is not None

    def current_xy(self) -> tuple[float, float] | None:
        if self.gaze_provider is not None:
            pos = self.gaze_provider()
            if pos is not None:
                return pos
        return None

    def current_state(self) -> tuple[float, float, np.ndarray | None]:
        if self.gaze_state_provider is not None:
            state = self.gaze_state_provider()
            if state is not None:
                return state
        gaze_xy = self.current_xy()
        if gaze_xy is not None:
            return (gaze_xy[0], gaze_xy[1], None)
        return (self.fallback_xy[0], self.fallback_xy[1], None)
