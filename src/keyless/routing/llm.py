"""LLM natural-language routing prompts over an injected provider.

All spoken utterances and silent-mode proposals are interpreted strictly by the
configured LLM/VLM — no keyword, regex, or fuzzy heuristic matching lives here.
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
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start != -1 and end != -1 and end > start:
        return cleaned[start : end + 1]
    return cleaned.strip("`").strip()


_INTENT_SCHEMA_DOC = """Allowed structured intents:
- `click_target`: {"intent": "click_target", "element_id": <int 1..N from ui_elements or null>, "target": "<short UI label>", "button": "left|right|double"}
- `click_here`: {"intent": "click_here", "button": "left|right|double"}
- `type_into`: {"intent": "type_into", "element_id": <int 1..N or null>, "target": "<field label>", "text": "<literal text>"}
- `type_text`: {"intent": "type_text", "text": "<literal text to type>"}
- `scroll`: {"intent": "scroll", "direction": "down|up|left|right|top|bottom", "amount": "small|normal|large", "continuous": "|start|stop|faster|slower"}
- `switch_tab`: {"intent": "switch_tab", "target": "<tab title or 1-based number>"}
- `new_tab`: {"intent": "new_tab", "query": "<optional URL or search query>"}
- `close_tab` | `next_tab` | `prev_tab` | `go_back` | `go_forward` | `reload`
- `open_web`: {"intent": "open_web", "target": "<website name or URL>"}
- `focus_app`: {"intent": "focus_app", "target": "<desktop application name>"}
- `next_window` | `prev_window` | `close_window` | `minimize_window` | `maximize_window`
- `window_snap`: {"intent": "window_snap", "direction": "left|right|up|down"}
- `key_press`: {"intent": "key_press", "key": "enter|escape|tab|space|backspace|copy|paste|cut|undo|redo|select_all|delete_line|page_up|page_down|overview|next_workspace|prev_workspace"}
- `media`: {"intent": "media", "action": "play|pause|mute|unmute|fullscreen|exit_fullscreen"}
- `browse`: {"intent": "browse", "goal": "<multi-step browser automation goal>"}
- `stop_browsing`: {"intent": "stop_browsing"}
- `terminal`: {"intent": "terminal", "instruction": "<shell command request>"}
- `ask`: {"intent": "ask", "question": "<user question to answer>"}
- `ignore`: {"intent": "ignore"} ONLY if casual conversation not directed at the computer."""


class LLMAgent:
    """Natural-language prompts executed against one injected provider."""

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
        window_title: str = "",
        ui_elements: list[dict[str, Any]] | None = None,
        open_tabs: list[str] | None = None,
        recent_actions: list[str] | None = None,
        browser_running: bool = False,
        screenshot_png: bytes | None = None,
    ) -> dict[str, Any]:
        """Interpret any natural-language utterance into structured desktop action JSON."""
        vision_note = (
            "A current screenshot of the user's screen is attached; use visible labels, "
            "buttons, tabs, and fields from the screenshot to pick the exact `element_id` or `target`. "
            if screenshot_png
            else ""
        )
        system = (
            "You are Keyless, a pure natural-language desktop & browser controller. "
            + vision_note
            + "Given the user's spoken utterance (which may contain fillers, self-corrections, "
            "deictic references like 'click it' / 'do it again', or ASR typos) and the current screen state, "
            "return ONLY valid JSON. For a single action return an object with `intent` and its fields. "
            "For multi-step requests (e.g. 'click search and type cats'), return {\"actions\": [<action>, ...]}.\n"
            + _INTENT_SCHEMA_DOC
            + "\nWhen clicking or typing into a visible control listed in `ui_elements`, "
            "set `element_id` to its exact integer `id` AND set `target` to its label. "
            "Use `browse` for multi-step web tasks (searching, watching a video, navigating sites). "
            "Use `stop_browsing` if `browser_running` is true and the user asks to stop/cancel."
        )
        payload: dict[str, Any] = {
            "utterance": transcript,
            "active_app": active_app,
            "window_title": window_title,
            "browser_running": browser_running,
        }
        if open_tabs:
            payload["open_tabs"] = open_tabs[:12]
        if ui_elements:
            payload["ui_elements"] = ui_elements[:20]
        if recent_actions:
            payload["recent_actions"] = recent_actions[-6:]
        user = json.dumps(payload, ensure_ascii=True)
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
