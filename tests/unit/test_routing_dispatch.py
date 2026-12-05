"""Routing seam tests: parsing output flows through the injected executor."""

from __future__ import annotations

from keyless.input.pointer import DryRunPointerBackend
from keyless.routing.commands import DispatchResult, KeyAction
from keyless.routing.dispatcher import VoiceCommandRouter


class _RecordingExecutor:
    def __init__(self) -> None:
        self.commands: list[object] = []

    def execute(self, command: object, *, raw: str, norm: str) -> DispatchResult:
        self.commands.append(command)
        return DispatchResult("fake", raw, type(command).__name__)


def test_router_hands_parsed_commands_to_the_executor() -> None:
    executor = _RecordingExecutor()
    router = VoiceCommandRouter(
        pointer=DryRunPointerBackend(1920, 1080), executor=executor
    )

    result = router.dispatch("Copy!")

    assert result.route == "fake"
    assert executor.commands == [
        KeyAction("copy", keys=("LEFTCTRL", "C"))
    ]


def test_router_compound_dispatch_runs_each_segment_through_the_executor() -> None:
    executor = _RecordingExecutor()
    router = VoiceCommandRouter(
        pointer=DryRunPointerBackend(1920, 1080), executor=executor
    )

    result = router.dispatch("type hello and press enter")

    assert [c.detail for c in executor.commands if isinstance(c, KeyAction)] == [
        "enter"
    ]
    assert result.route == "fake"
    assert result.payload is not None
    assert len(result.payload["steps"]) == 2
