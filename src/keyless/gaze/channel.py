"""Tear-free binary shared-memory IPC and atomic JSON snapshot for gaze state."""

from __future__ import annotations

import json
import os
import struct
import time
from dataclasses import dataclass, field
from multiprocessing import shared_memory
from pathlib import Path
from typing import Any

SHM_NAME = "keyless_gaze_v1"
LAYOUT_VERSION = 1

FLAG_FACE_DETECTED = 1 << 0
FLAG_BLINKING = 1 << 1
FLAG_SACCADE_JUMP = 1 << 2
FLAG_PTT_ACTIVE = 1 << 3
FLAG_DEV_MONITOR_BORDER = 1 << 4


@dataclass(frozen=True)
class Field:
    """One field of the shared segment; ``code`` is a ``struct`` format char."""

    name: str
    code: str

    @property
    def size(self) -> int:
        return struct.calcsize("=" + self.code)


@dataclass(frozen=True)
class SharedMemoryLayout:
    """The frozen binary layout of the gaze segment, offsets included.

    Bump ``version`` (and the segment name) for any field, order or width
    change: readers alias the segment without a handshake, so the format is
    part of the IPC wire contract.
    """

    name: str
    version: int
    fields: tuple[Field, ...]
    struct: struct.Struct = field(init=False, repr=False, compare=False)
    offsets: dict[str, int] = field(init=False, repr=False, compare=False)
    size: int = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        offsets: dict[str, int] = {}
        offset = 0
        for item in self.fields:
            offsets[item.name] = offset
            offset += item.size
        object.__setattr__(self, "offsets", offsets)
        object.__setattr__(
            self, "struct", struct.Struct("=" + "".join(f.code for f in self.fields))
        )
        object.__setattr__(self, "size", offset)

    def offset(self, name: str) -> int:
        return self.offsets[name]

    def pack(self, values: dict[str, Any]) -> bytes:
        return self.struct.pack(*(values[item.name] for item in self.fields))

    def unpack(self, buffer: Any) -> dict[str, Any]:
        unpacked = self.struct.unpack_from(buffer, 0)
        return {item.name: value for item, value in zip(self.fields, unpacked)}

    def pack_into(self, buffer: Any, values: dict[str, Any]) -> None:
        self.struct.pack_into(buffer, 0, *(values[item.name] for item in self.fields))


GAZE_STATE_LAYOUT = SharedMemoryLayout(
    name=SHM_NAME,
    version=LAYOUT_VERSION,
    fields=(
        Field("seq", "Q"),
        Field("x", "d"),
        Field("y", "d"),
        Field("flags", "I"),
        Field("reserved", "I"),
        Field("timestamp_ns", "Q"),
    ),
)
SHM_SIZE = GAZE_STATE_LAYOUT.size


@dataclass(frozen=True)
class GazeState:
    """Snapshot of the current gaze and trigger state."""

    x: float
    y: float
    flags: int
    timestamp_ns: int
    seq: int = 0


class SharedGazeWriter:
    """Writes gaze state to POSIX shared memory using an even/odd seqlock."""

    def __init__(
        self,
        shm_name: str = SHM_NAME,
        json_snapshot_path: Path | None = None,
    ) -> None:
        self.shm_name = shm_name
        self.json_snapshot_path = json_snapshot_path
        self._seq = 0
        self._last_json_ns = 0

        try:
            self._shm = shared_memory.SharedMemory(name=shm_name, create=True, size=SHM_SIZE)
            self._buf = self._shm.buf
            self._buf[:SHM_SIZE] = b"\x00" * SHM_SIZE
        except FileExistsError:
            # Attaching (e.g. a restarted publisher) must not erase the last committed
            # frame: resume from its sequence. An odd value is a torn write left by a
            # crashed writer; the next write commits past it.
            self._shm = shared_memory.SharedMemory(name=shm_name, create=False, track=False)
            self._buf = self._shm.buf
            existing = struct.unpack_from("=Q", self._buf, GAZE_STATE_LAYOUT.offset("seq"))[0]
            self._seq = existing - (existing & 1)

    def write(self, x: float, y: float, flags: int, timestamp_ns: int | None = None) -> None:
        """Atomically publish `(x, y, flags, timestamp_ns)` without tearing."""
        ts = time.monotonic_ns() if timestamp_ns is None else int(timestamp_ns)
        # Odd sequence number marks write-in-progress; even marks committed state.
        odd_seq = self._seq + 1
        even_seq = self._seq + 2
        seq_offset = GAZE_STATE_LAYOUT.offset("seq")
        struct.pack_into("=Q", self._buf, seq_offset, odd_seq)
        GAZE_STATE_LAYOUT.pack_into(
            self._buf,
            {
                "seq": odd_seq,
                "x": float(x),
                "y": float(y),
                "flags": int(flags),
                "reserved": 0,
                "timestamp_ns": ts,
            },
        )
        struct.pack_into("=Q", self._buf, seq_offset, even_seq)
        self._seq = even_seq

        if self.json_snapshot_path is not None and (ts - self._last_json_ns) >= 33_000_000:
            self._last_json_ns = ts
            self._write_atomic_json(x, y, flags, ts, even_seq)

    def _write_atomic_json(
        self, x: float, y: float, flags: int, timestamp_ns: int, seq: int
    ) -> None:
        assert self.json_snapshot_path is not None
        tmp_path = self.json_snapshot_path.with_suffix(".tmp")
        payload = json.dumps(
            {
                "x": round(x, 2),
                "y": round(y, 2),
                "flags": flags,
                "timestamp_ns": timestamp_ns,
                "seq": seq,
            }
        )
        tmp_path.write_text(payload)
        os.replace(tmp_path, self.json_snapshot_path)

    def close(self, unlink: bool = True) -> None:
        self._buf.release()
        self._shm.close()
        if unlink:
            try:
                self._shm.unlink()
            except FileNotFoundError:
                pass


class SharedGazeReader:
    """Lock-free reader for POSIX shared memory gaze state."""

    def __init__(self, shm_name: str = SHM_NAME) -> None:
        self.shm_name = shm_name
        self._shm = shared_memory.SharedMemory(name=shm_name, create=False, track=False)
        self._buf = self._shm.buf

    def read(self, max_retries: int = 8) -> GazeState | None:
        """Read a consistent snapshot; returns None if writer is mid-update beyond retries."""
        seq_offset = GAZE_STATE_LAYOUT.offset("seq")
        for _ in range(max_retries):
            seq1 = struct.unpack_from("=Q", self._buf, seq_offset)[0]
            if seq1 == 0:
                return None  # segment exists but no write has ever committed
            if seq1 & 1:
                continue
            values = GAZE_STATE_LAYOUT.unpack(self._buf)
            seq2 = struct.unpack_from("=Q", self._buf, seq_offset)[0]
            if values["seq"] == seq1 == seq2:
                return GazeState(
                    x=values["x"],
                    y=values["y"],
                    flags=values["flags"],
                    timestamp_ns=values["timestamp_ns"],
                    seq=seq2,
                )
        return None

    def close(self) -> None:
        self._buf.release()
        self._shm.close()


FACE_SHM_NAME = "keyless_face_v1"
FACE_LAYOUT_VERSION = 1

FACE_STATE_LAYOUT = SharedMemoryLayout(
    name=FACE_SHM_NAME,
    version=FACE_LAYOUT_VERSION,
    fields=(
        Field("seq", "Q"),
        Field("yaw_deg", "d"),
        Field("pitch_deg", "d"),
        Field("roll_deg", "d"),
        Field("blink_left", "f"),
        Field("blink_right", "f"),
        Field("flags", "I"),
        Field("reserved", "I"),
        Field("timestamp_ns", "Q"),
    ),
)
FACE_SHM_SIZE = FACE_STATE_LAYOUT.size


@dataclass(frozen=True)
class FaceState:
    """Lock-free head-pose (degrees) and per-eye blink scores sidecar."""

    yaw_deg: float
    pitch_deg: float
    roll_deg: float
    blink_left: float
    blink_right: float
    flags: int
    timestamp_ns: int
    seq: int = 0


class SharedFaceWriter:
    """Writes head-pose and per-eye blink scores to POSIX shared memory with an even/odd seqlock."""

    def __init__(self, shm_name: str = FACE_SHM_NAME) -> None:
        self.shm_name = shm_name
        self._seq = 0
        try:
            self._shm = shared_memory.SharedMemory(name=shm_name, create=True, size=FACE_SHM_SIZE)
            self._buf = self._shm.buf
            self._buf[:FACE_SHM_SIZE] = b"\x00" * FACE_SHM_SIZE
        except FileExistsError:
            self._shm = shared_memory.SharedMemory(name=shm_name, create=False, track=False)
            self._buf = self._shm.buf
            existing = struct.unpack_from("=Q", self._buf, FACE_STATE_LAYOUT.offset("seq"))[0]
            self._seq = existing - (existing & 1)

    def write(
        self,
        yaw_deg: float,
        pitch_deg: float,
        roll_deg: float,
        blink_left: float,
        blink_right: float,
        flags: int,
        timestamp_ns: int | None = None,
    ) -> None:
        ts = time.monotonic_ns() if timestamp_ns is None else int(timestamp_ns)
        odd_seq = self._seq + 1
        even_seq = self._seq + 2
        seq_offset = FACE_STATE_LAYOUT.offset("seq")
        struct.pack_into("=Q", self._buf, seq_offset, odd_seq)
        FACE_STATE_LAYOUT.pack_into(
            self._buf,
            {
                "seq": odd_seq,
                "yaw_deg": float(yaw_deg),
                "pitch_deg": float(pitch_deg),
                "roll_deg": float(roll_deg),
                "blink_left": float(blink_left),
                "blink_right": float(blink_right),
                "flags": int(flags),
                "reserved": 0,
                "timestamp_ns": ts,
            },
        )
        struct.pack_into("=Q", self._buf, seq_offset, even_seq)
        self._seq = even_seq

    def close(self, unlink: bool = True) -> None:
        self._buf.release()
        self._shm.close()
        if unlink:
            try:
                self._shm.unlink()
            except FileNotFoundError:
                pass


class SharedFaceReader:
    """Lock-free reader for POSIX shared memory head-pose & blink sidecar."""

    def __init__(self, shm_name: str = FACE_SHM_NAME) -> None:
        self.shm_name = shm_name
        self._shm = shared_memory.SharedMemory(name=shm_name, create=False, track=False)
        self._buf = self._shm.buf

    def read(self, max_retries: int = 8) -> FaceState | None:
        seq_offset = FACE_STATE_LAYOUT.offset("seq")
        for _ in range(max_retries):
            seq1 = struct.unpack_from("=Q", self._buf, seq_offset)[0]
            if seq1 == 0:
                return None
            if seq1 & 1:
                continue
            values = FACE_STATE_LAYOUT.unpack(self._buf)
            seq2 = struct.unpack_from("=Q", self._buf, seq_offset)[0]
            if values["seq"] == seq1 == seq2:
                return FaceState(
                    yaw_deg=values["yaw_deg"],
                    pitch_deg=values["pitch_deg"],
                    roll_deg=values["roll_deg"],
                    blink_left=values["blink_left"],
                    blink_right=values["blink_right"],
                    flags=values["flags"],
                    timestamp_ns=values["timestamp_ns"],
                    seq=seq2,
                )
        return None

    def close(self) -> None:
        self._buf.release()
        self._shm.close()
