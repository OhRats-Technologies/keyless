"""Grounding primitives for gaze-foveated voice clicks.

Tier 1 is a sub-millisecond fuzzy keyword match over OCR boxes; Tier 2 asks the
local VLM to pick a Set-of-Marks box. Both are pure functions over a captured
snapshot and the parsed intent.
"""

from __future__ import annotations

import logging
import re
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, Field
from rapidfuzz import fuzz

from keyless.routing.commands import ClickIntent
from keyless.vision.ui_detector import GazeROISnapshot, UIBoundingBox

if TYPE_CHECKING:
    from keyless.models.providers.base import Provider
    from keyless.vision.ui_detector import GazeUIDetector

logger = logging.getLogger(__name__)

_STOP_WORDS = {
    "on",
    "the",
    "a",
    "an",
    "button",
    "link",
    "icon",
    "box",
    "field",
    "tab",
    "area",
    "that",
    "says",
    "say",
    "reading",
    "reads",
    "labeled",
    "labelled",
    "called",
    "named",
    "with",
    "text",
    "where",
    "it",
    "place",
}


class GroundingSelection(BaseModel):
    """Structured JSON output schema enforced on the local VLM."""

    target_id: int = Field(
        description="Integer ID [1..N] of the bounding box matching the user's command, or 0 if none match."
    )
    offset_dx: int = Field(
        default=0,
        description="Optional pixel offset (-60..+60) from box center.",
    )
    offset_dy: int = Field(
        default=0,
        description="Optional vertical pixel offset (-40..+40) from box center.",
    )


def _clean_target_keywords(query: str) -> str:
    tokens = [t for t in re.split(r"\W+", query.lower()) if t and t not in _STOP_WORDS]
    return " ".join(tokens) if tokens else query.lower().strip()


def keyword_match(
    query: str,
    snapshot: GazeROISnapshot,
    *,
    threshold: float,
    search_all_text: bool = False,
) -> UIBoundingBox | None:
    """Return the best matching OCR box, prioritizing short exact labels."""
    clean_q = _clean_target_keywords(query)
    if not clean_q:
        return None
    q_tokens = clean_q.split()
    clean_q_ns = clean_q.replace(" ", "")

    candidates = (
        snapshot.all_text_boxes
        if (search_all_text and snapshot.all_text_boxes)
        else snapshot.boxes
    )
    best_box: UIBoundingBox | None = None
    best_score = 0.0

    for box in candidates:
        if not box.label:
            continue
        raw_lbl = box.label.strip()
        clean_lbl = _clean_target_keywords(raw_lbl)
        if not clean_lbl:
            continue
        lbl_tokens = clean_lbl.split()
        clean_lbl_ns = clean_lbl.replace(" ", "")

        exact_sim = fuzz.ratio(clean_q, clean_lbl)
        short_len = min(len(clean_q), len(clean_lbl))
        long_len = max(1, max(len(clean_q), len(clean_lbl)))
        len_ratio = min(1.0, (short_len + 1) / (long_len + 1))

        if all(qt in lbl_tokens for qt in q_tokens):
            extra_words = max(0, len(lbl_tokens) - len(q_tokens))
            sim = 96.0 - min(8.0, extra_words * 1.2)
        elif len(clean_q_ns) >= 5 and clean_q_ns in clean_lbl_ns and not raw_lbl.endswith("?"):
            ratio_ns = len(clean_q_ns) / max(1, len(clean_lbl_ns))
            sim = 86.0 if ratio_ns >= 0.35 else 74.0
        else:
            token_sim = fuzz.token_set_ratio(clean_q, clean_lbl) * (0.55 + 0.45 * len_ratio)
            partial_sim = (
                fuzz.partial_ratio(clean_q, raw_lbl.lower()) * (0.40 + 0.60 * len_ratio)
                if len(clean_lbl) >= 3 or len(clean_q) <= 3
                else 0.0
            )
            sim = max(exact_sim, token_sim, partial_sim)

        if exact_sim >= 88.0:
            sim += 12.0
        if raw_lbl.endswith("?"):
            sim -= 10.0

        gaze_penalty = (
            min(4.0, box.gaze_dist_px * 0.005)
            if search_all_text
            else min(14.0, box.gaze_dist_px * 0.035)
        )
        eff_score = sim - gaze_penalty

        if eff_score > best_score:
            best_score = eff_score
            best_box = box

    if best_box is not None and best_score >= threshold:
        return best_box
    return None


def vlm_som_grounding(
    intent: ClickIntent,
    snapshot: GazeROISnapshot,
    *,
    model_name: str,
    screen_w: int,
    screen_h: int,
    enable_vlm: bool,
    provider: Provider | None,
    ollama_client: Any,
    detector: GazeUIDetector,
    app_id: str = "",
) -> tuple[int, int] | None:
    """Ask the local VLM to pick a Set-of-Marks box and return screen coordinates."""
    if not enable_vlm or not snapshot.boxes or not snapshot.som_png_bytes:
        return None

    box_lines: list[str] = []
    for b in snapshot.boxes:
        desc = f'"{b.label}"' if b.label else f"<{b.kind}>"
        box_lines.append(f"[{b.mark_id}] {desc} (dist={int(b.gaze_dist_px)}px)")
    box_directory = "\n".join(box_lines)

    sys_prompt = (
        "You are a low-latency Linux UI grounding agent. "
        "The user is looking near the cyan circle in this screenshot crop. "
        "Green and cyan numbered boxes [1..N] mark clickable text, buttons, and icons. "
        "Select the exact target_id that matches the user's command. "
        "Return JSON matching the schema."
    )
    user_prompt = (
        f"User command: '{intent.action} {intent.target_query}'\n"
        f"Detected candidate boxes (sorted by closeness to eye gaze):\n{box_directory}\n"
        "Return JSON with target_id (or 0 if not visible)."
    )

    try:
        if provider is not None:
            raw_content = provider.complete(
                sys_prompt,
                user_prompt,
                json=True,
                images=[snapshot.som_png_bytes],
            ).strip()
        else:
            resp = ollama_client.chat(
                model=model_name,
                messages=[
                    {"role": "system", "content": sys_prompt},
                    {
                        "role": "user",
                        "images": [snapshot.som_png_bytes],
                        "content": user_prompt,
                    },
                ],
                format=GroundingSelection.model_json_schema(),
                keep_alive=-1,
                think=False,
                options={
                    "temperature": 0.0,
                    "num_ctx": 4096,
                    "num_predict": 48,
                    "draft_num_predict": 0,
                },
            )
            raw_content = (resp.message.content or "").strip()
    except Exception as exc:
        logger.warning("VLM grounding call failed (%s): %s", model_name, exc)
        return None
    if not raw_content:
        return None
    selection = GroundingSelection.model_validate_json(raw_content)
    if selection.target_id <= 0:
        return None

    for b in snapshot.boxes:
        if b.mark_id == selection.target_id:
            if (
                not b.label
                and b.width <= 80
                and b.height <= 80
                and hasattr(detector, "icon_bank")
            ):
                lx1 = max(0, b.global_x1 - snapshot.crop_x)
                ly1 = max(0, b.global_y1 - snapshot.crop_y)
                lx2 = min(snapshot.crop_w, b.global_x2 - snapshot.crop_x)
                ly2 = min(snapshot.crop_h, b.global_y2 - snapshot.crop_y)
                icon_patch = snapshot.raw_bgr[ly1:ly2, lx1:lx2]
                detector.icon_bank.save_icon_patch(
                    intent.target_query, icon_patch, app_id=app_id
                )

            cx, cy = b.center_xy
            tx = max(0, min(screen_w - 1, cx + int(selection.offset_dx)))
            ty = max(0, min(screen_h - 1, cy + int(selection.offset_dy)))
            return tx, ty

    return None
