"""Latest Parakeet transcript (final or provisional) shared with the overlay."""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from typing import Any
from pathlib import Path


@dataclass(frozen=True)
class TranscriptState:
    text: str
    timestamp_ns: int
    seq: int
    source: str = "parakeet"
    final: bool = True
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def age_s(self) -> float:
        return max(0.0, (time.monotonic_ns() - self.timestamp_ns) / 1_000_000_000.0)


def read_transcript(path: Path) -> TranscriptState | None:
    try:
        data = json.loads(path.read_text())
        text = str(data.get("text", "")).strip()
        if not text:
            return None
        raw_meta = data.get("meta")
        return TranscriptState(
            text=text,
            timestamp_ns=int(data.get("timestamp_ns", 0)),
            seq=int(data.get("seq", 0)),
            source=str(data.get("source", "parakeet")),
            final=bool(data.get("final", True)),
            meta=dict(raw_meta) if isinstance(raw_meta, dict) else {},
        )
    except (OSError, ValueError, TypeError):
        return None


def write_transcript(
    path: Path,
    text: str,
    *,
    source: str = "parakeet",
    final: bool = True,
    timestamp_ns: int | None = None,
    meta: dict[str, Any] | None = None,
) -> TranscriptState | None:
    clean = " ".join(str(text).split())
    if not clean:
        return None
    previous = read_transcript(path)
    meta_copy = dict(meta) if isinstance(meta, dict) else {}
    state = TranscriptState(
        text=clean,
        timestamp_ns=time.monotonic_ns() if timestamp_ns is None else int(timestamp_ns),
        seq=(previous.seq + 1) if previous is not None else 1,
        source=source,
        final=bool(final),
        meta=meta_copy,
    )
    payload: dict[str, Any] = {
        "text": state.text,
        "timestamp_ns": state.timestamp_ns,
        "seq": state.seq,
        "source": state.source,
        "final": state.final,
    }
    if meta_copy:
        payload["meta"] = meta_copy
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload))
        os.replace(tmp, path)
    except OSError:
        return None
    return state


LEVEL_FILE_NAME = "level.json"


@dataclass(frozen=True)
class LevelState:
    """Microphone RMS (0..1 full scale) from the listener, stamped with wall-clock time."""

    rms: float
    timestamp_s: float

    @property
    def age_s(self) -> float:
        return max(0.0, time.time() - self.timestamp_s)


def level_path_for(transcript_path: Path) -> Path:
    """The level file sits beside the transcript so both share one data directory."""
    return transcript_path.with_name(LEVEL_FILE_NAME)


def read_level(path: Path) -> LevelState | None:
    try:
        data = json.loads(path.read_text())
        return LevelState(
            rms=max(0.0, float(data.get("rms", 0.0))),
            timestamp_s=float(data.get("timestamp_s", 0.0)),
        )
    except (OSError, ValueError, TypeError):
        return None


def write_level(path: Path, rms: float) -> None:
    """Replace the level file atomically; a failed write only drops one meter frame."""
    tmp = path.with_name(path.name + ".tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp.write_text(json.dumps({"rms": float(rms), "timestamp_s": time.time()}))
        os.replace(tmp, path)
    except OSError:
        return




ASSISTANT_FILE_NAME = "assistant.json"


@dataclass(frozen=True)
class AssistantState:
    """Live LLM reasoning, action, and response state shared with the HUD overlay."""

    phase: str
    transcript: str = ""
    reasoning: str = ""
    response: str = ""
    action: str = ""
    target: str = ""
    coords: tuple[int, int] | None = None
    model: str = ""
    seq: int = 0
    timestamp_s: float = 0.0

    @property
    def age_s(self) -> float:
        return max(0.0, time.time() - self.timestamp_s)

    def as_dict(self) -> dict[str, object]:
        return {
            "phase": self.phase,
            "transcript": self.transcript,
            "reasoning": self.reasoning,
            "response": self.response,
            "action": self.action,
            "target": self.target,
            "coords": list(self.coords) if self.coords is not None else None,
            "model": self.model,
            "seq": self.seq,
            "age_s": round(self.age_s, 2),
        }


def assistant_path_for(transcript_path: Path) -> Path:
    return transcript_path.with_name(ASSISTANT_FILE_NAME)


def read_assistant_state(path: Path) -> AssistantState | None:
    try:
        data = json.loads(path.read_text())
        phase = str(data.get("phase", "")).strip()
        if not phase:
            return None
        raw_coords = data.get("coords")
        coords: tuple[int, int] | None = None
        if isinstance(raw_coords, list) and len(raw_coords) == 2:
            coords = (int(raw_coords[0]), int(raw_coords[1]))
        return AssistantState(
            phase=phase,
            transcript=str(data.get("transcript", "")),
            reasoning=str(data.get("reasoning", "")),
            response=str(data.get("response", "")),
            action=str(data.get("action", "")),
            target=str(data.get("target", "")),
            coords=coords,
            model=str(data.get("model", "")),
            seq=int(data.get("seq", 0)),
            timestamp_s=float(data.get("timestamp_s", 0.0)),
        )
    except (OSError, ValueError, TypeError):
        return None


def write_assistant_state(
    path: Path,
    *,
    phase: str,
    transcript: str = "",
    reasoning: str = "",
    response: str = "",
    action: str = "",
    target: str = "",
    coords: tuple[int, int] | None = None,
    model: str = "",
) -> AssistantState | None:
    previous = read_assistant_state(path)
    state = AssistantState(
        phase=phase,
        transcript=transcript.strip(),
        reasoning=reasoning.strip(),
        response=response.strip(),
        action=action.strip(),
        target=target.strip(),
        coords=coords,
        model=model.strip(),
        seq=(previous.seq + 1) if previous is not None else 1,
        timestamp_s=time.time(),
    )
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_text(
            json.dumps(
                {
                    "phase": state.phase,
                    "transcript": state.transcript,
                    "reasoning": state.reasoning,
                    "response": state.response,
                    "action": state.action,
                    "model": model,
                    "target": state.target,
                    "coords": list(state.coords) if state.coords is not None else None,
                    "seq": state.seq,
                    "timestamp_s": state.timestamp_s,
                }
            )
        )
        os.replace(tmp, path)
    except OSError:
        return None
    return state


__all__ = [
    "AssistantState",
    "assistant_path_for",
    "read_assistant_state",
    "write_assistant_state",
    "LevelState",
    "TranscriptState",
    "level_path_for",
    "read_level",
    "read_transcript",
    "write_level",
    "write_transcript",
]
