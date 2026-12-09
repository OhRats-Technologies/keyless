"""The only contract between a gaze model and the rest of Keyless."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import NewType, Protocol

import numpy as np

# Unit tags. They are documentation plus a type-checker guard: no runtime cost,
# so a float crossing a boundary always says which coordinate space it is in.
Pixels = NewType("Pixels", float)
Normalized = NewType("Normalized", float)  # display-local coordinate in [0, 1]
Radians = NewType("Radians", float)
Degrees = NewType("Degrees", float)
Millimeters = NewType("Millimeters", float)


@dataclass(frozen=True)
class GazeFrame:
    """One screen-space gaze observation, in global desktop pixels.

    ``feat`` is optional and model-defined. It exists so a future target model
    can consume the same stream without the daemon serializing feature arrays.
    ``confidence`` is 1.0 when the source has no calibrated uncertainty.
    """

    x: Pixels
    y: Pixels
    ts: float = 0.0
    flags: int = 0
    confidence: float = 1.0
    feat: np.ndarray | None = None
    yaw_deg: float = 0.0
    pitch_deg: float = 0.0
    roll_deg: float = 0.0
    blink_left: float = 0.0
    blink_right: float = 0.0

    def __post_init__(self) -> None:
        if not self.ts:
            object.__setattr__(self, "ts", time.monotonic())
        if not 0.0 <= self.confidence <= 1.0:
            raise ValueError("confidence must be in [0, 1]")


class GazeSource(Protocol):
    """A pull-based gaze stream."""

    def read(self) -> GazeFrame | None:
        """Return the newest frame, or None when no writer is active."""

    def close(self) -> None:
        """Release any OS resources held by the source."""


__all__ = [
    "Degrees",
    "GazeFrame",
    "GazeSource",
    "Millimeters",
    "Normalized",
    "Pixels",
    "Radians",
]
