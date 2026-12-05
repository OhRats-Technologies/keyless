"""Voice command routing, LLM helpers, and Linux hotkey resolution."""

from __future__ import annotations

import pytest

from keyless.input.pointer import DryRunPointerBackend
from keyless.routing.dispatcher import VoiceCommandRouter
from keyless.routing.llm import LLMAgent, _strip_code_fences


def test_voice_router_deterministic_type_and_terminal() -> None:
    ptr = DryRunPointerBackend(3440, 1440)

    class _StubLLM(LLMAgent):
        def generate_shell_command(self, instruction: str, cwd=None, files_preview=None) -> str:
            return f"ls -lh # {instruction}"

    router = VoiceCommandRouter(pointer=ptr, llm_agent=_StubLLM(backend="ollama"))

    assert router.dispatch("Scroll down.").route == "deterministic"
    assert ptr.scrolls == [(0, -4)]

    assert router.dispatch("Copy!").route == "deterministic"
    assert ptr.combos[-1] == ("LEFTCTRL", "C")

    assert router.dispatch("Type: Hello, world!").route == "type"
    assert ptr.typed_texts[-1] == "Hello, world!"

    assert router.dispatch("Terminal show hidden files").route == "terminal"
    assert ptr.typed_texts[-1] == "ls -lh # show hidden files"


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
