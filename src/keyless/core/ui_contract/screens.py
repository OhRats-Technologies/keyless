"""The Activity and Setup screens."""

from __future__ import annotations

from typing import Any

from keyless.core.ui_contract.capabilities import permission_rows
from keyless.core.ui_contract.rows import Row, Section, StatusRow, TextRow

_ACTIVITY_LIMIT = 10


def activity_sections(history: list[dict[str, Any]]) -> list[Section]:
    rows: list[Row] = []
    for item in history[:_ACTIVITY_LIMIT]:
        if not isinstance(item, dict):
            continue
        heard = str(item.get("transcript") or "").strip() or "Action"
        outcome = str(item.get("target") or item.get("result") or item.get("route") or "").strip()
        rows.append(TextRow(title=heard, detail=outcome))
    if not rows:
        rows.append(
            TextRow(
                title="No activity yet",
                detail="Spoken actions and clicks appear here.",
            )
        )
    return [Section("Recent activity", tuple(rows))]


def setup_screen(*, capabilities: dict[str, Any], setup: dict[str, Any]) -> dict[str, Any]:
    steps = [str(step) for step in setup.get("steps") or ()]
    state = setup.get("state") if isinstance(setup.get("state"), dict) else {}
    current = str(state.get("step", ""))
    completed = {str(item) for item in state.get("completed") or ()}
    complete = bool(setup.get("complete"))

    sections: list[Section] = []
    step_rows: list[Row] = []
    for step in steps:
        if complete or step in completed:
            step_rows.append(StatusRow(title=step.capitalize(), state="ok", detail="Done"))
        elif step == current:
            step_rows.append(StatusRow(title=step.capitalize(), state="idle", detail="Current step"))
        else:
            step_rows.append(StatusRow(title=step.capitalize(), state="idle", detail="Not started"))
    if step_rows:
        sections.append(Section("Steps", tuple(step_rows)))

    permissions = permission_rows(capabilities)
    if permissions:
        sections.append(Section("Permissions", tuple(permissions)))

    sections.append(
        Section(
            "Gaze engine",
            (
                TextRow(
                    title="Voice control is ready",
                    detail="Gaze v2 learns from natural clicks when it ships. No calibration.",
                ),
            ),
        )
    )
    return {
        "title": "Set up Keyless",
        "steps": steps,
        "current": current,
        "complete": complete,
        "sections": [section.as_dict() for section in sections],
    }
