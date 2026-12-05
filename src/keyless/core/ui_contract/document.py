"""Assemble the schema-v1 screen document from engine snapshots."""

from __future__ import annotations

from typing import Any

from keyless.core.ui_contract.home import home_sections
from keyless.core.ui_contract.rows import ROW_KINDS, Screen
from keyless.core.ui_contract.screens import activity_sections, setup_screen
from keyless.core.ui_contract.settings import settings_sections

SCHEMA_VERSION = 1

__all__ = ["ROW_KINDS", "SCHEMA_VERSION", "build_ui_state"]


def actions_document() -> dict[str, Any]:
    ui = {"method": "POST", "path": "/v1/ui/action"}
    return {
        name: {**ui, "id": name}
        for name in (
            "start",
            "pause",
            "allow",
            "set_config",
            "setup",
            "select_camera",
            "models_download",
            "models_cancel",
            "diagnostics",
        )
    }


def build_ui_state(
    *,
    capabilities: dict[str, Any],
    doctor: dict[str, Any],
    config: dict[str, Any],
    history: list[dict[str, Any]],
    model: dict[str, Any],
    setup: dict[str, Any],
    status: dict[str, Any],
    specs: list[dict[str, Any]],
) -> dict[str, Any]:
    """Build the schema-v1 screen document for every shell."""
    home = Screen(
        "Home",
        tuple(
            home_sections(
                capabilities=capabilities,
                doctor=doctor,
                config=config,
                history=history,
                model=model,
                status=status,
                specs=specs,
            )
        ),
    )
    activity = Screen("Activity", tuple(activity_sections(history)))
    settings = Screen(
        "Settings",
        tuple(settings_sections(capabilities=capabilities, config=config, specs=specs)),
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "screens": {
            "home": home.as_dict(),
            "activity": activity.as_dict(),
            "settings": settings.as_dict(),
            "setup": setup_screen(capabilities=capabilities, setup=setup),
        },
        "actions": actions_document(),
    }
