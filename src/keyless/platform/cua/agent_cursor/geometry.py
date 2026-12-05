"""Point and rectangle helpers for the agent-cursor overlay."""

from __future__ import annotations


def lerp(
    a: tuple[float, float], b: tuple[float, float], t: float
) -> tuple[float, float]:
    t = max(0.0, min(1.0, t))
    return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)


def contains(bounds: dict, x: float, y: float) -> bool:
    try:
        left = float(bounds["x"])
        top = float(bounds["y"])
        width = float(bounds["width"])
        height = float(bounds["height"])
    except (KeyError, TypeError, ValueError):
        return False
    return left <= x < left + width and top <= y < top + height


__all__ = ["contains", "lerp"]
