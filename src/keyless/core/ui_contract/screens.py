"""The Activity and Setup screens."""

from __future__ import annotations

from typing import Any

from keyless.core.ui_contract.rows import PermissionRow, Row, Section, StatusRow, TextRow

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
        rows.append(TextRow(title="No activity yet"))
    return [Section("Activity", tuple(rows))]


def _setup_steps(setup: dict[str, Any]) -> list[Section]:
    steps = [step for step in setup.get("steps") or () if isinstance(step, dict)]
    complete = bool(setup.get("complete"))
    rows: list[Row] = []
    for step in steps:
        step_id = str(step.get("id", ""))
        title = str(step.get("title") or step_id)
        rows.append(StatusRow(title=title, state="ok" if complete else "idle"))
    return [Section("Setup", tuple(rows))] if rows else []


def _permission_sections(setup: dict[str, Any]) -> list[Section]:
    rows: list[Row] = []
    for step in setup.get("permissions") or ():
        if not isinstance(step, dict):
            continue
        state = str(step.get("state", "unknown"))
        rows.append(
            PermissionRow(
                id=str(step.get("id", "")),
                title=str(step.get("title") or step.get("id", "")),
                state=state,
                optional=False,
                needs_restart=bool(step.get("needs_restart")),
            )
        )
    return [Section("Permissions", tuple(rows))] if rows else []


def setup_screen(*, setup: dict[str, Any]) -> dict[str, Any]:
    steps = [str(step.get("id", "")) for step in setup.get("steps") or () if isinstance(step, dict)]
    current = str((setup.get("current") or {}).get("id", ""))
    complete = bool(setup.get("complete"))
    sections: list[Section] = [
        *_setup_steps(setup),
        *_permission_sections(setup),
    ]
    return {
        "title": "Set up Keyless",
        "steps": steps,
        "current": current,
        "complete": complete,
        "sections": [section.as_dict() for section in sections],
    }
