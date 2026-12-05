"""Voice command routing, LLM helpers, and Linux hotkey resolution."""

from __future__ import annotations

import pytest

from keyless.input.pointer import DryRunPointerBackend
from keyless.ipc.state import FLAG_FACE_DETECTED, SharedGazeReader, SharedGazeWriter
from keyless.routing.dispatcher import VoiceCommandRouter
from keyless.routing.llm import LLMAgent, _strip_code_fences


def test_voice_router_deterministic_type_terminal_and_browser() -> None:
    ptr = DryRunPointerBackend(3440, 1440)
    shm_name = "kk_test_router_gaze"
    writer = SharedGazeWriter(shm_name=shm_name)
    try:
        writer.write(2450.0, 810.0, FLAG_FACE_DETECTED)
        reader = SharedGazeReader(shm_name=shm_name)
        try:
            class _StubLLM(LLMAgent):
                def generate_shell_command(self, instruction: str, cwd=None, files_preview=None) -> str:
                    return f"ls -lh # {instruction}"

            browser_events = []
            router = VoiceCommandRouter(
                pointer=ptr,
                llm_agent=_StubLLM(backend="ollama"),
                gaze_reader=reader,
                browser_callback=browser_events.append,
            )

            r1 = router.dispatch("Scroll down.")
            assert r1.route == "deterministic"
            assert ptr.scrolls == [(0, -4)]

            r2 = router.dispatch("Copy!")
            assert r2.route == "deterministic"
            assert ptr.combos[-1] == ("LEFTCTRL", "C")

            r3 = router.dispatch("Type: Hello, world!")
            assert r3.route == "type"
            assert ptr.typed_texts[-1] == "Hello, world!"

            r4 = router.dispatch("Terminal show hidden files")
            assert r4.route == "terminal"
            assert ptr.typed_texts[-1] == "ls -lh # show hidden files"

            r5 = router.dispatch("Browser summarize this table")
            assert r5.route == "browser"
            assert len(browser_events) == 1
            assert browser_events[0]["gaze"] == {"x": 2450.0, "y": 810.0}

            inproc_router = VoiceCommandRouter(
                pointer=ptr,
                gaze_reader=reader,
                gaze_provider=lambda: (3100.0, 420.0),
                browser_callback=browser_events.append,
            )
            inproc_router.dispatch("What's this?")
            assert browser_events[-1]["gaze"] == {"x": 3100.0, "y": 420.0}
        finally:
            reader.close()
    finally:
        writer.close(unlink=True)


def test_llm_helpers_and_hotkey_resolution(monkeypatch) -> None:
    evdev = pytest.importorskip("evdev")
    from keyless.platform.linux.hotkeys import resolve_hotkey_code

    assert _strip_code_fences("```bash\ntar -xzvf a.tar.gz\n```") == "tar -xzvf a.tar.gz"
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert LLMAgent(backend="auto").backend == "ollama"
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    assert LLMAgent(backend="auto").backend == "gemini"
    assert resolve_hotkey_code("RIGHTCTRL") == evdev.ecodes.KEY_RIGHTCTRL
    assert resolve_hotkey_code("BTN_SIDE") == evdev.ecodes.BTN_SIDE
