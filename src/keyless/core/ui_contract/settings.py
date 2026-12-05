"""The Settings screen: config specs grouped by their declared group."""

from __future__ import annotations

from typing import Any, Iterable

from keyless.core.ui_contract.rows import ActionRow, PickerRow, Row, Section, TextRow


def display_value(value: Any) -> str:
    if value is None:
        return "System default"
    if isinstance(value, bool):
        return "On" if value else "Off"
    text = str(value).strip()
    return text or "Not set"


def apply_suffix(spec: dict[str, Any]) -> str:
    return "restart required" if spec.get("apply") == "restart" else "applies immediately"


def platform_specs(specs: Iterable[dict[str, Any]], platform: str) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    for spec in specs:
        if not isinstance(spec, dict):
            continue
        if spec.get("hidden"):
            continue
        platforms = spec.get("platforms") or ["all"]
        if "all" in platforms or platform in platforms:
            selected.append(spec)
    return selected


def _row_for(spec: dict[str, Any], config: dict[str, Any]) -> Row:
    key = str(spec.get("key", ""))
    label = str(spec.get("label") or key)
    value = config.get(key)
    if str(spec.get("control", "text")) == "select":
        options = tuple(
            {"label": str(option), "value": str(option)} for option in spec.get("options") or ()
        )
        return PickerRow(
            title=label,
            options=options,
            selected=str(value),
            action="set_config",
            key=key,
        )
    return TextRow(title=label, detail=f"{display_value(value)} ({apply_suffix(spec)})")


def settings_sections(
    *,
    capabilities: dict[str, Any],
    config: dict[str, Any],
    specs: list[dict[str, Any]],
) -> list[Section]:
    platform = str(capabilities.get("platform", ""))
    grouped: dict[str, list[Row]] = {}
    for spec in platform_specs(specs, platform):
        key = str(spec.get("key", ""))
        parent = spec.get("visible_when")
        if parent and not config.get(str(parent)):
            continue
        grouped.setdefault(str(spec.get("group") or "Settings"), []).append(_row_for(spec, config))
    sections = [Section(group, tuple(rows)) for group, rows in grouped.items()]
    sections.append(
        Section(
            "Diagnostics",
            (
                TextRow(
                    title="Full report",
                    detail="Capabilities, cameras, audio, speech, and providers.",
                ),
                ActionRow(title="Run diagnostics", action="diagnostics", style="link"),
            ),
        )
    )
    return sections
