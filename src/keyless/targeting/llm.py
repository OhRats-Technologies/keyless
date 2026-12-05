"""Injected vision-model scorer for the last ladder rung.

The scorer is a pure selection over data the caller already gathered: a
Set-of-Marks pick over a gaze crop.  No pointer, no cursor, no click lives here.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

import ollama
from pydantic import BaseModel, Field

from keyless.vision.ui_detector import GazeROISnapshot

if TYPE_CHECKING:
    from keyless.models.providers.base import Provider
    from keyless.targeting.resolve import TargetRequest

logger = logging.getLogger(__name__)


class SomSelection(BaseModel):
    """Structured JSON output enforced on the visual model."""

    target_id: int = Field(
        description="Integer ID [1..N] of the bounding box matching the command, or 0 if none match."
    )
    offset_dx: int = Field(default=0, description="Optional pixel offset (-60..+60) from box centre.")
    offset_dy: int = Field(default=0, description="Optional vertical offset (-40..+40) from box centre.")


class LlmGrounding:
    """Set-of-Marks selection over an injected provider (Ollama by default)."""

    def __init__(
        self,
        *,
        model_name: str,
        provider: Provider | None = None,
        ollama_client: Any | None = None,
    ) -> None:
        self.model_name = model_name
        self._provider = provider
        self._ollama = ollama_client if ollama_client is not None else ollama

    def warm(self) -> bool:
        """Load the model and keep it resident."""
        try:
            if self._provider is not None:
                self._provider.warm()
            else:
                self._ollama.chat(
                    model=self.model_name,
                    messages=[{"role": "user", "content": "ready"}],
                    keep_alive=-1,
                    think=False,
                    options={"num_predict": 1, "draft_num_predict": 0},
                )
            return True
        except Exception as exc:
            logger.warning("Failed to warm VLM '%s': %s", self.model_name, exc)
            return False

    def select_som(
        self, request: TargetRequest, snapshot: GazeROISnapshot
    ) -> tuple[int, int, int] | None:
        """Ask the visual model to pick a Set-of-Marks box: ``(mark_id, dx, dy)``."""
        if not snapshot.boxes or not snapshot.som_png_bytes:
            return None

        box_lines = [
            f'[{b.mark_id}] "{b.label}"' if b.label else f"[{b.mark_id}] <{b.kind}>"
            for b in snapshot.boxes
        ]
        system = (
            "You are a low-latency UI grounding agent. "
            "The user is looking near the reticle in this screenshot crop. "
            "Numbered boxes [1..N] mark clickable text, buttons, and icons. "
            "Select the exact target_id that matches the user's command. "
            "Return JSON matching the schema."
        )
        user = (
            f"User command: '{request.action} {request.query}'\n"
            "Detected candidate boxes (sorted by closeness to eye gaze):\n"
            + "\n".join(box_lines)
            + "\nReturn JSON with target_id (or 0 if not visible)."
        )
        raw = self._complete(system, user, SomSelection.model_json_schema(), snapshot.som_png_bytes)
        if not raw:
            return None
        try:
            selection = SomSelection.model_validate_json(raw)
        except ValueError:
            return None
        if selection.target_id <= 0:
            return None
        return selection.target_id, int(selection.offset_dx), int(selection.offset_dy)

    def _complete(self, system: str, user: str, schema: dict[str, Any], image: bytes) -> str:
        try:
            if self._provider is not None:
                return self._provider.complete(system, user, json=True, images=[image]).strip()
            resp = self._ollama.chat(
                model=self.model_name,
                messages=[
                    {"role": "system", "content": system},
                    {"role": "user", "images": [image], "content": user},
                ],
                format=schema,
                keep_alive=-1,
                think=False,
                options={
                    "temperature": 0.0,
                    "num_ctx": 4096,
                    "num_predict": 48,
                    "draft_num_predict": 0,
                },
            )
            return (resp.message.content or "").strip()
        except Exception as exc:
            logger.warning("VLM grounding call failed (%s): %s", self.model_name, exc)
            return ""


__all__ = ["LlmGrounding", "SomSelection"]
