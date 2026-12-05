"""Read capability and permission snapshots without trusting their shape."""

from __future__ import annotations

from typing import Any

from keyless.core.ui_contract.rows import PermissionRow, StatusRow

_AVAILABLE_STATUSES = ("available", "degraded")


def capability_map(report: dict[str, Any]) -> dict[str, Any]:
    items = report.get("capabilities")
    return items if isinstance(items, dict) else {}


def capability(report: dict[str, Any], name: str) -> dict[str, Any] | None:
    value = capability_map(report).get(name)
    return value if isinstance(value, dict) else None


def cap_status(report: dict[str, Any], name: str) -> str | None:
    cap = capability(report, name)
    return str(cap.get("status", "")) if cap is not None else None


def cap_detail(report: dict[str, Any], name: str) -> str:
    cap = capability(report, name)
    return str(cap.get("detail", "")) if cap is not None else ""


def available(report: dict[str, Any], name: str) -> bool:
    return cap_status(report, name) in _AVAILABLE_STATUSES


def status_row(
    title: str,
    status: str | None,
    detail: str = "",
    *,
    degraded_state: str = "warn",
) -> StatusRow | None:
    if status is None:
        return None
    if status == "available":
        state = "ok"
    elif status == "degraded":
        state = degraded_state
    elif status in ("needs_permission", "needs_restart"):
        state = "warn"
    elif status in ("unavailable", "unsupported_platform"):
        return None
    else:
        state = "idle"
    return StatusRow(title=title, state=state, detail=detail)


def permission_rows(report: dict[str, Any]) -> list[PermissionRow]:
    rows: list[PermissionRow] = []
    permissions = report.get("permissions")
    if not isinstance(permissions, dict):
        return rows
    for name, info in permissions.items():
        if not isinstance(info, dict):
            continue
        state = str(info.get("state", "unknown"))
        rows.append(
            PermissionRow(
                id=str(name),
                title=str(name).replace("_", " ").capitalize(),
                state=state,
                optional=False,
                needs_restart=state == "needs_restart",
            )
        )
    return rows
