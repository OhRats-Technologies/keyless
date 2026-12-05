"""Short-lived focus memory: what the user just pointed at, clicked, or asked for.

A follow-up like "click it", "do that" or "continue" resolves against the most
recent successful action instead of starting over. Clicks and opens reuse the
semantic target (a fresh label lookup handles a page that moved); a browser
goal can be resumed by its transcript.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass
from collections import deque

CLICK_WINDOW_S = 45.0
RESUME_WINDOW_S = 600.0

_CLICK_RE = re.compile(
    r"^(?:click|press|select|tap|pick|choose)(?:\s+(?:it|that|this|the one|that one))?$"
    r"|^(?:do|just do|go for) (?:it|that)$"
    r"|^(?:do it now|do that now|go ahead|yes do it|yes do that|yeah do it|confirm|that one|the one|it"
    r"|click and do it|click and do that|just do it)$",
    re.IGNORECASE,
)
_OPEN_RE = re.compile(r"^open (?P<what>it|that|this|the one|that one)$", re.IGNORECASE)
_RESUME_RE = re.compile(
    r"^(?:continue|resume|go on|keep going|carry on|pick up where you left off)$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class FocusEvent:
    """One action worth remembering."""

    t: float
    transcript: str
    route: str
    target: str = ""
    url: str = ""
    coords: tuple[int, int] | None = None
    ok: bool = True


@dataclass(frozen=True)
class Resume:
    kind: str  # "click" | "open" | "resume"
    event: FocusEvent


class FocusMemory:
    """A small ring of recent actions plus deictic resolution."""

    def __init__(self, limit: int = 12) -> None:
        self._events: deque[FocusEvent] = deque(maxlen=limit)

    def record(self, event: FocusEvent) -> None:
        if event.ok:
            self._events.append(event)

    def last(self) -> FocusEvent | None:
        return self._events[-1] if self._events else None

    def resolve(self, transcript: str, *, now: float | None = None) -> Resume | None:
        text = re.sub(r"[^\w\s]", " ", (transcript or "")).strip()
        text = re.sub(r"\s+", " ", text)
        if not text:
            return None
        moment = time.monotonic() if now is None else now
        last = self.last()
        if last is None:
            return None

        if _RESUME_RE.match(text):
            if moment - last.t <= RESUME_WINDOW_S and last.route == "browser_agent":
                return Resume("resume", last)
            return None
        if moment - last.t > CLICK_WINDOW_S:
            return None
        if _OPEN_RE.match(text) and (last.url or last.target):
            return Resume("open", last)
        if (
            _CLICK_RE.match(text)
            and (last.target or last.coords)
            and last.route not in ("open_url", "browser_agent")
        ):
            return Resume("click", last)
        return None
