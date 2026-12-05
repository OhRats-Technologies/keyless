"""The closed set of UI row kinds and the screen document types."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, ClassVar

ROW_KINDS: tuple[str, ...] = ("status", "action", "permission", "progress", "picker", "text")


def _compact(payload: dict[str, Any]) -> dict[str, Any]:
    """Drop empty optional fields so the document stays terse."""
    return {key: value for key, value in payload.items() if value not in (None, "", [])}


@dataclass(frozen=True)
class StatusRow:
    title: str
    state: str = "idle"
    detail: str = ""
    kind: ClassVar[str] = "status"

    def as_dict(self) -> dict[str, Any]:
        return _compact(
            {"kind": self.kind, "title": self.title, "state": self.state, "detail": self.detail}
        )


@dataclass(frozen=True)
class ActionRow:
    title: str
    action: str
    style: str = "link"
    enabled: bool = True
    kind: ClassVar[str] = "action"

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "title": self.title,
            "action": self.action,
            "style": self.style,
            "enabled": self.enabled,
        }


@dataclass(frozen=True)
class PermissionRow:
    id: str
    title: str
    state: str
    optional: bool = False
    needs_restart: bool = False
    kind: ClassVar[str] = "permission"

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "id": self.id,
            "title": self.title,
            "state": self.state,
            "optional": self.optional,
            "needs_restart": self.needs_restart,
        }


@dataclass(frozen=True)
class ProgressRow:
    title: str
    fraction: float | None = None
    indeterminate: bool = False
    kind: ClassVar[str] = "progress"

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"kind": self.kind, "title": self.title}
        if self.fraction is not None:
            payload["fraction"] = self.fraction
        payload["indeterminate"] = self.indeterminate
        return payload


@dataclass(frozen=True)
class PickerRow:
    """Self-describing picker: selecting an option POSTs ``{action, key: value}``.

    ``key`` is the config field the action patches (``set_config``) or the
    camera slot ``select_camera`` writes.
    """

    title: str
    options: tuple[dict[str, Any], ...]
    selected: Any = None
    action: str = "set_config"
    key: str = ""
    kind: ClassVar[str] = "picker"

    def as_dict(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "title": self.title,
            "options": list(self.options),
            "selected": self.selected,
            "action": self.action,
            "key": self.key,
        }


@dataclass(frozen=True)
class TextRow:
    title: str
    detail: str = ""
    kind: ClassVar[str] = "text"

    def as_dict(self) -> dict[str, Any]:
        return _compact({"kind": self.kind, "title": self.title, "detail": self.detail})


Row = StatusRow | ActionRow | PermissionRow | ProgressRow | PickerRow | TextRow


@dataclass(frozen=True)
class Section:
    title: str
    rows: tuple[Row, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, Any]:
        return {"title": self.title, "rows": [row.as_dict() for row in self.rows]}


@dataclass(frozen=True)
class Screen:
    title: str
    sections: tuple[Section, ...] = field(default_factory=tuple)

    def as_dict(self) -> dict[str, Any]:
        return {"title": self.title, "sections": [section.as_dict() for section in self.sections]}
