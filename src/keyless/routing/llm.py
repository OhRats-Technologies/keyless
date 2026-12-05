"""Prompt logic for voice routing over an injected provider.

Provider choice lives in ``keyless.models.providers.selection``; this module
only knows how to turn a provider completion into a structured route.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any

from keyless.models.providers.base import Provider


def _strip_code_fences(text: str) -> str:
    cleaned = text.strip()
    m = re.match(r"^```[a-zA-Z0-9_-]*\n(.*?)\n```$", cleaned, flags=re.DOTALL)
    if m:
        return m.group(1).strip()
    return cleaned.strip("`").strip()


class LLMAgent:
    """Voice-assistant prompts executed against one injected provider."""

    def __init__(self, provider: Provider) -> None:
        self.provider = provider

    def complete(self, system_prompt: str, user_prompt: str, json_mode: bool = False) -> str:
        return self.provider.complete(system_prompt, user_prompt, json=json_mode)

    def answer_question(
        self,
        question: str,
        *,
        context: str = "",
        screenshot_png: bytes | None = None,
    ) -> str:
        """Generate a concise spoken-friendly response for Keyless voice assistance."""
        vision_note = (
            "A current screenshot of the user's screen is attached; answer using what is visible when relevant. "
            if screenshot_png
            else ""
        )
        system = (
            "You are Keyless, a calm, concise hands-free desktop voice assistant. "
            + vision_note
            + "Answer in 1 to 3 clear spoken sentences using plain text with no markdown formatting, "
            "no bullet lists, and no code fences."
        )
        user = f"Context:\n{context[:2000]}\n\nQuestion: {question}" if context else question
        caps = getattr(self.provider, "capabilities", None)
        if screenshot_png and caps is not None and getattr(caps, "image_input", False):
            try:
                return _strip_code_fences(
                    self.provider.complete(system, user, json=False, images=[screenshot_png])
                )
            except Exception:
                pass
        return _strip_code_fences(self.complete(system, user, json_mode=False))

    def generate_shell_command(
        self,
        instruction: str,
        cwd: str | None = None,
        files_preview: list[str] | None = None,
    ) -> str:
        """Translate a natural-language terminal request into a single bash command."""
        cur_dir = cwd or os.getcwd()
        if files_preview is None:
            try:
                files_preview = sorted(os.listdir(cur_dir))[:30]
            except OSError:
                files_preview = []
        system = (
            "You translate voice requests into a single concise Linux bash command. "
            "Return ONLY the raw bash command on one line with no explanation or markdown."
        )
        user = (
            f"Working directory: {cur_dir}\n"
            f"Files: {', '.join(files_preview)}\n"
            f"Request: {instruction}"
        )
        return _strip_code_fences(self.complete(system, user, json_mode=False))

    def route_voice_intent(
        self,
        transcript: str,
        *,
        active_app: str = "",
        screenshot_png: bytes | None = None,
    ) -> dict[str, Any]:
        """Classify a natural-language voice utterance into a structured desktop intent JSON."""
        vision_note = (
            "A current screenshot of the user's screen is attached; use visible labels, "
            "buttons, tabs, and fields from the screenshot to pick the exact `target`. "
            if screenshot_png
            else ""
        )
        system = (
            "You are the intent router for Keyless, a hands-free desktop voice controller. "
            + vision_note
            + "Given a spoken utterance (which may contain ASR typos like 'geeless' for 'keyless'), "
            "return ONLY valid JSON with key `intent` and any relevant fields.\n"
            "Allowed intents:\n"
            "- `click_target`: {\"intent\": \"click_target\", \"target\": \"<short UI element label>\", \"button\": \"left|right|double\"}\n"
            "- `click_here`: {\"intent\": \"click_here\", \"button\": \"left|right|double\"}\n"
            "- `switch_tab`: {\"intent\": \"switch_tab\", \"target\": \"<tab name or number>\"}\n"
            "- `open_web`: {\"intent\": \"open_web\", \"target\": \"<website name or URL>\"}\n"
            "- `focus_app`: {\"intent\": \"focus_app\", \"target\": \"<app name>\"}\n"
            "- `next_window` / `prev_window` / `close_window` / `minimize_window` / `maximize_window`\n"
            "- `scroll`: {\"intent\": \"scroll\", \"direction\": \"down|up|left|right|top|bottom\", \"amount\": \"small|normal|large\"}\n"
            "- `type_text`: {\"intent\": \"type_text\", \"text\": \"<literal text>\"}\n"
            "- `type_into`: {\"intent\": \"type_into\", \"target\": \"<field name>\", \"text\": \"<literal text>\"}\n"
            "- `key_press`: {\"intent\": \"key_press\", \"key\": \"enter|escape|tab|space|backspace|copy|paste|undo|redo\"}\n"
            "- `media`: {\"intent\": \"media\", \"action\": \"play|pause|mute|unmute|fullscreen|exit_fullscreen\"}\n"
            "- `terminal`: {\"intent\": \"terminal\", \"instruction\": \"<shell request>\"}\n"
            "- `ask`: {\"intent\": \"ask\", \"question\": \"<question>\"}\n"
            "- `ignore`: {\"intent\": \"ignore\"} ONLY if clearly casual conversation not aimed at the computer.\n"
            "Prefer `click_target` when the user wants to press/click a visible button, link, or tab. NEVER use `type_text` for commands starting with open, close, click, go to, switch, or search."
        )
        ctx = f"Active app: {active_app}\n" if active_app else ""
        user = f"{ctx}Spoken utterance: {transcript}"
        caps = getattr(self.provider, "capabilities", None)
        if screenshot_png and caps is not None and getattr(caps, "image_input", False):
            try:
                raw = _strip_code_fences(
                    self.provider.complete(system, user, json=True, images=[screenshot_png])
                )
                return dict(json.loads(raw))
            except Exception:
                pass
        raw = _strip_code_fences(self.complete(system, user, json_mode=True))
        return dict(json.loads(raw))

    def close(self) -> None:
        self.provider.close()
