"""Process-wide tap for model reasoning (thinking tokens).

Providers open a ``ThoughtStream`` around a completion and feed it the
reasoning text as it grows; subscribers (the HUD, the history recorder) see
immutable ``Thought`` snapshots. Reasoning never changes a provider's return
value, so the tap is purely observational.
"""

from __future__ import annotations

import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

_CLOSED = re.compile(r"<think>(.*?)</think>", re.DOTALL | re.IGNORECASE)
_OPEN = re.compile(r"<think>(.*)$", re.DOTALL | re.IGNORECASE)


def split_think(text: str) -> tuple[str, str]:
    """Split ``<think>`` reasoning from the answer; tolerates an unclosed tag mid-stream."""
    parts = [m.strip() for m in _CLOSED.findall(text)]
    rest = _CLOSED.sub("", text)
    tail = _OPEN.search(rest)
    if tail:
        parts.append(tail.group(1).strip())
        rest = rest[: tail.start()]
    return "\n\n".join(p for p in parts if p), rest.strip()


@dataclass(frozen=True)
class Thought:
    stream_id: int
    model: str
    text: str
    started_s: float
    ended_s: float | None = None

    @property
    def done(self) -> bool:
        return self.ended_s is not None

    @property
    def seconds(self) -> float:
        return max(0.0, (self.ended_s if self.ended_s is not None else time.time()) - self.started_s)


Listener = Callable[[Thought], None]


class ReasoningTap:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._listeners: list[Listener] = []
        self._next_id = 0

    def subscribe(self, listener: Listener) -> Callable[[], None]:
        with self._lock:
            self._listeners.append(listener)

        def unsubscribe() -> None:
            with self._lock:
                if listener in self._listeners:
                    self._listeners.remove(listener)

        return unsubscribe

    def open(self, model: str) -> "ThoughtStream":
        with self._lock:
            self._next_id += 1
            return ThoughtStream(self, self._next_id, model)

    def _emit(self, thought: Thought) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(thought)
            except Exception:
                pass  # observers must never break a completion


class ThoughtStream:
    """One completion's reasoning; ``close`` is idempotent and emits only if text exists."""

    def __init__(self, tap: ReasoningTap, stream_id: int, model: str) -> None:
        self._tap = tap
        self._id = stream_id
        self._model = model
        self._started = time.time()
        self._text = ""
        self._closed = False

    def update(self, text: str) -> None:
        text = text.strip()
        if self._closed or not text or text == self._text:
            return
        self._text = text
        self._tap._emit(Thought(self._id, self._model, text, self._started))

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._text:
            self._tap._emit(Thought(self._id, self._model, self._text, self._started, time.time()))


TAP = ReasoningTap()


@dataclass(frozen=True)
class ToolCall:
    """One executed agent tool call, with the reasoning that chose it."""

    n: int
    tool: str
    target: str
    outcome: str
    ok: bool
    thought: str
    model: str
    think_s: float
    run_s: float


class ToolTap:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._listeners: list[Callable[[ToolCall], None]] = []

    def subscribe(self, listener: Callable[[ToolCall], None]) -> None:
        with self._lock:
            self._listeners.append(listener)

    def emit(self, call: ToolCall) -> None:
        with self._lock:
            listeners = list(self._listeners)
        for listener in listeners:
            try:
                listener(call)
            except Exception:
                pass


TOOLS = ToolTap()

__all__ = ["TAP", "TOOLS", "ReasoningTap", "Thought", "ThoughtStream", "ToolCall", "ToolTap", "split_think"]
