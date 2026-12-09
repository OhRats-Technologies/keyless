"""Latest Parakeet transcript or Silent Mode HUD state shared between daemon and overlay."""

from __future__ import annotations

import json
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class TranscriptState:
    text: str
    timestamp_ns: int
    seq: int
    source: str = "parakeet"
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
        meta = dict(raw_meta) if isinstance(raw_meta, dict) else {}
        return TranscriptState(
            text=text,
            timestamp_ns=int(data.get("timestamp_ns", 0)),
            seq=int(data.get("seq", 0)),
            source=str(data.get("source", "parakeet")),
            meta=meta,
        )
    except (OSError, ValueError, TypeError):
        return None


def write_transcript(
    path: Path,
    text: str,
    *,
    source: str = "parakeet",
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
        meta=meta_copy,
    )
    payload: dict[str, Any] = {
        "text": state.text,
        "timestamp_ns": state.timestamp_ns,
        "seq": state.seq,
        "source": state.source,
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


__all__ = ["TranscriptState", "read_transcript", "write_transcript"]
