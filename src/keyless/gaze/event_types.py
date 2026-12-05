"""Typed projection of a schema-v0 event.

:mod:`keyless.gaze.schema` owns the dict wire format and its validation; this
module lifts a valid mapping into frozen sections (:func:`parse_event`) and
writes it back (:meth:`Event.to_dict`).  The pair is inverse up to
canonicalization, and unknown keys are carried through so a newer event can be
read and written without loss.

The section tag is the field name (``frame``, ``screen``, ``prediction``,
``interaction``).  :class:`Event` is the tagged union of those sections; at
least one is present.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from keyless.gaze.schema import (
    BBox,
    Point,
    SECTIONS,
    SchemaViolation,
    SectionTag,
    validate_event,
)


def _extra(data: Mapping[str, Any], known: frozenset[str]) -> dict[str, Any]:
    """Unknown keys pass through so a typed event can be written back losslessly."""
    return {key: value for key, value in data.items() if key not in known}


def _optional(data: Mapping[str, Any], key: str) -> Any:
    return data.get(key)


@dataclass(frozen=True)
class HeadPose:
    yaw: float
    pitch: float
    roll: float

    def to_dict(self) -> dict[str, float]:
        return {"yaw": self.yaw, "pitch": self.pitch, "roll": self.roll}

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> HeadPose:
        return cls(yaw=float(data["yaw"]), pitch=float(data["pitch"]), roll=float(data["roll"]))


@dataclass(frozen=True)
class FrameSection:
    cams: tuple[str, ...] = ()
    landmarks: tuple[Any, ...] = ()
    features: tuple[float, ...] = ()
    head_pose: HeadPose | None = None
    eye_crops: Mapping[str, str | None] = field(default_factory=dict)
    extra: Mapping[str, Any] = field(default_factory=dict)

    _KNOWN = frozenset({"cams", "landmarks", "features", "head_pose", "eye_crops"})

    def __post_init__(self) -> None:
        present = (
            self.cams
            or self.landmarks
            or self.features
            or self.head_pose
            or self.eye_crops
            or self.extra
        )
        if not present:
            raise SchemaViolation("frame section must contain at least one field")

    def to_dict(self) -> dict[str, Any]:
        data = dict(self.extra)
        if self.cams:
            data["cams"] = list(self.cams)
        if self.landmarks:
            data["landmarks"] = list(self.landmarks)
        if self.features:
            data["features"] = list(self.features)
        if self.head_pose is not None:
            data["head_pose"] = self.head_pose.to_dict()
        if self.eye_crops:
            data["eye_crops"] = dict(self.eye_crops)
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> FrameSection:
        head_pose = data.get("head_pose")
        return cls(
            cams=tuple(str(cam) for cam in data.get("cams") or ()),
            landmarks=tuple(data.get("landmarks") or ()),
            features=tuple(float(value) for value in data.get("features") or ()),
            head_pose=HeadPose.from_dict(head_pose) if head_pose is not None else None,
            eye_crops=dict(data.get("eye_crops") or {}),
            extra=_extra(data, cls._KNOWN),
        )


@dataclass(frozen=True)
class ScreenCandidate:
    id: str
    bbox: BBox
    role: str | None = None
    text: str | None = None
    visual: str | None = None
    score: float | None = None
    source: str | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)

    _KNOWN = frozenset({"id", "bbox", "role", "text", "visual", "score", "source"})

    def to_dict(self) -> dict[str, Any]:
        data = dict(self.extra)
        data["id"] = self.id
        data["bbox"] = list(self.bbox)
        for key, value in (
            ("role", self.role),
            ("text", self.text),
            ("visual", self.visual),
            ("score", self.score),
            ("source", self.source),
        ):
            if value is not None:
                data[key] = value
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ScreenCandidate:
        bbox = data["bbox"]
        score = data.get("score")
        return cls(
            id=str(data["id"]),
            bbox=(float(bbox[0]), float(bbox[1]), float(bbox[2]), float(bbox[3])),
            role=_optional(data, "role"),
            text=_optional(data, "text"),
            visual=_optional(data, "visual"),
            score=None if score is None else float(score),
            source=_optional(data, "source"),
            extra=_extra(data, cls._KNOWN),
        )


@dataclass(frozen=True)
class ScreenSection:
    display_id: int | None = None
    app: str | None = None
    window_id: int | None = None
    screenshot: str | None = None
    candidates: tuple[ScreenCandidate, ...] = ()
    extra: Mapping[str, Any] = field(default_factory=dict)

    _KNOWN = frozenset({"display_id", "app", "window_id", "screenshot", "candidates"})

    def to_dict(self) -> dict[str, Any]:
        data = dict(self.extra)
        if self.display_id is not None:
            data["display_id"] = self.display_id
        if self.app is not None:
            data["app"] = self.app
        if self.window_id is not None:
            data["window_id"] = self.window_id
        if self.screenshot is not None:
            data["screenshot"] = self.screenshot
        data["candidates"] = [candidate.to_dict() for candidate in self.candidates]
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ScreenSection:
        return cls(
            display_id=data.get("display_id"),
            app=_optional(data, "app"),
            window_id=data.get("window_id"),
            screenshot=_optional(data, "screenshot"),
            candidates=tuple(
                ScreenCandidate.from_dict(candidate) for candidate in data.get("candidates") or ()
            ),
            extra=_extra(data, cls._KNOWN),
        )


@dataclass(frozen=True)
class PredictionSection:
    top: str | None = None
    p: float | None = None
    entropy: float | None = None
    pixel: Point | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)

    _KNOWN = frozenset({"top", "p", "entropy", "pixel"})

    def to_dict(self) -> dict[str, Any]:
        data = dict(self.extra)
        data["top"] = self.top
        if self.p is not None:
            data["p"] = self.p
        if self.entropy is not None:
            data["entropy"] = self.entropy
        if self.pixel is not None:
            data["pixel"] = list(self.pixel)
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> PredictionSection:
        pixel = data.get("pixel")
        p = data.get("p")
        entropy = data.get("entropy")
        return cls(
            top=_optional(data, "top"),
            p=None if p is None else float(p),
            entropy=None if entropy is None else float(entropy),
            pixel=None if pixel is None else (float(pixel[0]), float(pixel[1])),
            extra=_extra(data, cls._KNOWN),
        )


@dataclass(frozen=True)
class InteractionSection:
    kind: str
    mouse: Point | None = None
    target: str | None = None
    voice: str | None = None
    accepted: bool | None = None
    latency_ms: float | None = None
    extra: Mapping[str, Any] = field(default_factory=dict)

    _KNOWN = frozenset({"kind", "mouse", "target", "voice", "accepted", "latency_ms"})

    def __post_init__(self) -> None:
        if not isinstance(self.kind, str) or not self.kind:
            raise SchemaViolation("interaction.kind must be a non-empty string")

    def to_dict(self) -> dict[str, Any]:
        data = dict(self.extra)
        data["kind"] = self.kind
        data["mouse"] = None if self.mouse is None else list(self.mouse)
        data["target"] = self.target
        data["voice"] = self.voice
        data["accepted"] = self.accepted
        if self.latency_ms is not None:
            data["latency_ms"] = self.latency_ms
        return data

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> InteractionSection:
        mouse = data.get("mouse")
        latency = data.get("latency_ms")
        return cls(
            kind=str(data["kind"]),
            mouse=None if mouse is None else (float(mouse[0]), float(mouse[1])),
            target=_optional(data, "target"),
            voice=_optional(data, "voice"),
            accepted=data.get("accepted"),
            latency_ms=None if latency is None else float(latency),
            extra=_extra(data, cls._KNOWN),
        )


Section = FrameSection | ScreenSection | PredictionSection | InteractionSection


@dataclass(frozen=True)
class Event:
    """One typed v0 event; sections are discriminated by their field name."""

    session_id: str
    ts_ns: int
    frame: FrameSection | None = None
    screen: ScreenSection | None = None
    prediction: PredictionSection | None = None
    interaction: InteractionSection | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.session_id, str) or not self.session_id:
            raise SchemaViolation("session_id must be a non-empty string")
        if isinstance(self.ts_ns, bool) or not isinstance(self.ts_ns, int) or self.ts_ns < 0:
            raise SchemaViolation("ts_ns must be a non-negative integer")
        if not self.section_tags:
            raise SchemaViolation("event needs at least one section: " + ", ".join(SECTIONS))

    @property
    def section_tags(self) -> tuple[str, ...]:
        return tuple(tag for tag in SECTIONS if getattr(self, tag) is not None)

    def section(self, tag: SectionTag) -> Section | None:
        return getattr(self, tag)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"session_id": self.session_id, "ts_ns": self.ts_ns}
        for tag in SECTIONS:
            section = getattr(self, tag)
            if section is not None:
                data[tag] = section.to_dict()
        return data


def parse_event(event: Mapping[str, Any]) -> Event:
    """Lift a valid v0 mapping into typed sections; raise on any violation."""
    errors = validate_event(event)
    if errors:
        raise SchemaViolation("; ".join(errors))
    frame = event.get("frame")
    screen = event.get("screen")
    prediction = event.get("prediction")
    interaction = event.get("interaction")
    return Event(
        session_id=event["session_id"],
        ts_ns=event["ts_ns"],
        frame=FrameSection.from_dict(frame) if frame is not None else None,
        screen=ScreenSection.from_dict(screen) if screen is not None else None,
        prediction=PredictionSection.from_dict(prediction) if prediction is not None else None,
        interaction=InteractionSection.from_dict(interaction) if interaction is not None else None,
    )


__all__ = [
    "Event",
    "FrameSection",
    "HeadPose",
    "InteractionSection",
    "PredictionSection",
    "ScreenCandidate",
    "ScreenSection",
    "Section",
    "parse_event",
]
