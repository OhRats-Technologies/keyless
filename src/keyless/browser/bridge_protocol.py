"""Wire protocol between the daemon and the Keyless browser extension.

Every message is a frozen dataclass with a literal `type` discriminator. Encoding
produces exactly the JSON shape the extension already speaks; decoding validates
the discriminator and field types. The extension manifests and content scripts
are the other half of this contract — change both sides together.
"""

from __future__ import annotations

import types
from collections.abc import Mapping
from dataclasses import MISSING, dataclass, fields
from typing import Any, Literal, Union, cast, get_args, get_origin, get_type_hints


class BridgeProtocolError(ValueError):
    """A message that does not match the browser-extension protocol."""


@dataclass(frozen=True)
class TabInfo:
    """Open browser tab metadata."""

    tab_id: int
    window_id: int
    index: int
    active: bool
    title: str
    url: str


@dataclass(frozen=True)
class DOMCandidate:
    """Interactive DOM element returned by the browser extension."""

    dom_id: int
    tag: str
    role: str
    primary_label: str
    visible_text: str
    aria_label: str
    icon_hints: str
    aliases: list[str]
    gaze_dist_px: float
    screen_x: int
    screen_y: int
    is_editable: bool = False


DomAction = Literal["click", "double_click", "type_into", "focus", "hover"]
TabDirection = Literal["next", "prev"]


@dataclass(frozen=True)
class GazeUpdate:
    gaze_x: float
    gaze_y: float
    mon_x: int = 0
    mon_y: int = 0
    mon_w: int = 0
    mon_h: int = 0


@dataclass(frozen=True)
class PointerAnchor:
    global_x: int
    global_y: int


@dataclass(frozen=True)
class GetDomCandidates:
    gaze_x: float
    gaze_y: float
    mon_x: int = 0
    mon_y: int = 0
    mon_w: int = 0
    mon_h: int = 0


@dataclass(frozen=True)
class ExecuteDomAction:
    dom_id: int
    action: DomAction = "click"
    text: str = ""
    press_enter: bool = False


@dataclass(frozen=True)
class ExecuteMediaAction:
    media_action: str


@dataclass(frozen=True)
class ScrollDom:
    gaze_x: float
    gaze_y: float
    direction: str = "down"
    amount: str = "normal"
    continuous: str = ""


@dataclass(frozen=True)
class GetActiveTab:
    pass


@dataclass(frozen=True)
class ListTabs:
    pass


@dataclass(frozen=True)
class SwitchTabDirection:
    direction: TabDirection


@dataclass(frozen=True)
class SwitchTabId:
    tab_id: int


@dataclass(frozen=True)
class NewTab:
    url: str | None = None


@dataclass(frozen=True)
class CloseTab:
    tab_id: int | None = None


BridgeCommand = Union[
    GazeUpdate,
    PointerAnchor,
    GetDomCandidates,
    ExecuteDomAction,
    ExecuteMediaAction,
    ScrollDom,
    GetActiveTab,
    ListTabs,
    SwitchTabDirection,
    SwitchTabId,
    NewTab,
    CloseTab,
]


@dataclass(frozen=True)
class CommandResponse:
    req_id: str
    ok: bool
    data: dict[str, Any] | None = None
    error: str | None = None


@dataclass(frozen=True)
class PassiveMouseClick:
    screen_x: int
    screen_y: int


BridgeEvent = CommandResponse | PassiveMouseClick

_WIRE_TYPE: dict[type, str] = {
    GazeUpdate: "gaze_update",
    PointerAnchor: "pointer_anchor",
    GetDomCandidates: "get_dom_candidates",
    ExecuteDomAction: "execute_dom_action",
    ExecuteMediaAction: "execute_media_action",
    ScrollDom: "scroll_dom",
    GetActiveTab: "get_active_tab",
    ListTabs: "list_tabs",
    SwitchTabDirection: "switch_tab",
    SwitchTabId: "switch_tab",
    NewTab: "new_tab",
    CloseTab: "close_tab",
}
_BY_WIRE_TYPE: dict[str, type] = {
    wire: cls
    for cls, wire in _WIRE_TYPE.items()
    if cls not in (SwitchTabDirection, SwitchTabId)
}


def encode_command(command: BridgeCommand, req_id: str | None = None) -> dict[str, Any]:
    """Serialize a command to the exact JSON object the extension expects."""
    kind = _WIRE_TYPE.get(type(command))
    if kind is None:
        raise BridgeProtocolError(f"not a bridge command: {command!r}")
    if req_id is not None and isinstance(command, (GazeUpdate, PointerAnchor)):
        raise BridgeProtocolError(f"{type(command).__name__} never carries a req_id")
    payload: dict[str, Any] = {"type": kind}
    for field in fields(command):
        value = getattr(command, field.name)
        if isinstance(value, float):
            value = round(value, 1)
        if value is not None:
            payload[field.name] = value
    if req_id is not None:
        payload["req_id"] = req_id
    return payload


def decode_command(payload: Mapping[str, Any]) -> BridgeCommand:
    kind = payload.get("type")
    if kind == "switch_tab":
        cls = SwitchTabId if "tab_id" in payload else SwitchTabDirection
    else:
        cls = _BY_WIRE_TYPE.get(kind)
        if cls is None:
            raise BridgeProtocolError(f"unknown bridge message type {kind!r}")
    return cast(BridgeCommand, _build(cls, payload))


def _build(cls: type, payload: Mapping[str, Any]) -> Any:
    hints = get_type_hints(cls)
    kwargs: dict[str, Any] = {}
    for field in fields(cls):
        if field.name not in payload:
            if field.default is MISSING and field.default_factory is MISSING:
                raise BridgeProtocolError(
                    f"missing {field.name!r} in {payload.get('type')!r} message"
                )
            continue
        kwargs[field.name] = _coerce(payload[field.name], hints[field.name], field.name)
    return cls(**kwargs)


def _coerce(value: Any, hint: Any, name: str) -> Any:
    origin = get_origin(hint)
    if origin is Literal:
        options = get_args(hint)
        if value not in options:
            raise BridgeProtocolError(f"invalid {name!r}: {value!r} not in {options}")
        return value
    if origin in (Union, types.UnionType):
        inner = [arg for arg in get_args(hint) if arg is not type(None)]
        if value is None:
            return None
        return _coerce(value, inner[0], name)
    if hint is float:
        return float(value)
    if hint is int:
        return int(value)
    if hint is bool:
        return bool(value)
    if hint is str:
        return str(value)
    raise BridgeProtocolError(f"unsupported field type {hint!r} for {name!r}")


def encode_event(event: BridgeEvent) -> dict[str, Any]:
    match event:
        case PassiveMouseClick():
            return {
                "type": "passive_mouse_click",
                "screen_x": event.screen_x,
                "screen_y": event.screen_y,
            }
        case CommandResponse():
            payload: dict[str, Any] = {"req_id": event.req_id, "ok": event.ok}
            if event.data is not None:
                payload["data"] = event.data
            if event.error is not None:
                payload["error"] = event.error
            return payload
        case _:
            raise BridgeProtocolError(f"not a bridge event: {event!r}")


def decode_event(payload: Mapping[str, Any]) -> BridgeEvent | None:
    if payload.get("type") == "passive_mouse_click":
        try:
            return PassiveMouseClick(
                screen_x=int(payload["screen_x"]),
                screen_y=int(payload["screen_y"]),
            )
        except (KeyError, TypeError, ValueError):
            return None
    req_id = payload.get("req_id")
    if req_id is None:
        return None
    data = payload.get("data")
    error = payload.get("error")
    return CommandResponse(
        req_id=str(req_id),
        ok=bool(payload.get("ok", False)),
        data=data if isinstance(data, dict) else None,
        error=str(error) if error is not None else None,
    )
