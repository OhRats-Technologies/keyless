"""Deictic follow-ups resolve against the last remembered action."""

from __future__ import annotations

import time

from keyless.input.pointer import DryRunPointerBackend
from keyless.routing.commands import DispatchResult
from keyless.routing.continuity import FocusEvent, FocusMemory
from keyless.routing.dispatcher import VoiceCommandRouter


def _event(**overrides) -> FocusEvent:
    base = dict(t=time.monotonic(), transcript="open youtube", route="open_url",
                target="YouTube", url="https://www.youtube.com")
    base.update(overrides)
    return FocusEvent(**base)


def test_click_follow_ups_resolve_within_the_window():
    memory = FocusMemory()
    memory.record(_event(route="focus_app"))
    assert memory.resolve("click it").kind == "click"
    assert memory.resolve("do it").kind == "click"
    assert memory.resolve("click, and do it").kind == "click"
    assert memory.resolve("go ahead").kind == "click"


def test_stale_focus_falls_through():
    memory = FocusMemory()
    memory.record(_event(t=0.0, route="focus_app"))
    assert memory.resolve("click it", now=10_000.0) is None


def test_open_and_resume():
    memory = FocusMemory()
    memory.record(_event())
    assert memory.resolve("open it").kind == "open"
    memory.record(_event(route="browser_agent", target="", url="",
                         transcript="open youtube and play cocomelon"))
    resume = memory.resolve("continue")
    assert resume is not None and resume.kind == "resume"


def test_router_reissues_the_remembered_target(monkeypatch):
    router = VoiceCommandRouter(DryRunPointerBackend(1440, 900))
    router._focus.record(_event(route="focus_app"))
    seen: list[str] = []

    def fake(transcript: str, *, _from_llm: bool = False) -> DispatchResult:
        seen.append(transcript)
        return DispatchResult("gaze_vlm_click", transcript, "ok")

    monkeypatch.setattr(router, "_dispatch_single", fake)
    result = router.dispatch("click, and do it")
    assert seen == ["click YouTube"]
    assert result.route == "gaze_vlm_click"


def test_router_resumes_the_remembered_goal(monkeypatch):
    router = VoiceCommandRouter(DryRunPointerBackend(1440, 900))
    router._focus.record(_event(route="browser_agent", target="", url="",
                                transcript="open youtube and play cocomelon"))
    seen: list[str] = []

    def fake(transcript: str, *, _from_llm: bool = False) -> DispatchResult:
        seen.append(transcript)
        return DispatchResult("browser_agent", transcript, "resumed")

    monkeypatch.setattr(router, "_dispatch_single", fake)
    router.dispatch("continue")
    assert seen == ["open youtube and play cocomelon"]
