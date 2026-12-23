"""Zero-flash, in-memory Wayland desktop capture via XDG ScreenCast + PipeWire.

Replaces discrete ``org.freedesktop.portal.Screenshot`` D-Bus calls (which trigger
GNOME's white screen flash and write PNGs to disk) with a persistent PipeWire
video stream backed by ``org.freedesktop.portal.ScreenCast`` and a saved
``restore_token`` (``persist_mode=2``) so the user is only prompted once.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any

import numpy as np

from keyless.config.paths import current_paths

logger = logging.getLogger(__name__)

_PORTAL_BUS = "org.freedesktop.portal.Desktop"
_PORTAL_PATH = "/org/freedesktop/portal/desktop"
_SC_IFACE = "org.freedesktop.portal.ScreenCast"
_REQ_IFACE = "org.freedesktop.portal.Request"
_TOKEN_FILENAME = "screencast_token.json"


def _die_with_parent() -> None:
    try:
        import ctypes
        import signal

        ctypes.CDLL("libc.so.6", use_errno=True).prctl(1, signal.SIGTERM)
    except Exception:
        pass


def screencast_available() -> bool:
    """Return True if GStreamer `pipewiresrc` and a D-Bus session bus are available."""
    if not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        return False
    if not shutil.which("gst-launch-1.0") or not shutil.which("gst-inspect-1.0"):
        return False
    try:
        res = subprocess.run(
            ["gst-inspect-1.0", "pipewiresrc"],
            capture_output=True,
            timeout=2.0,
            check=False,
        )
        return res.returncode == 0
    except Exception:
        return False


def _token_path() -> Path:
    return current_paths().data_dir / _TOKEN_FILENAME


def _load_restore_token() -> str:
    try:
        data = json.loads(_token_path().read_text(encoding="utf-8"))
        return str(data.get("restore_token") or "").strip()
    except (OSError, ValueError, TypeError):
        return ""


def _save_restore_token(token: str) -> None:
    if not token:
        return
    try:
        path = _token_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"restore_token": token}), encoding="utf-8")
    except OSError:
        pass


class PipeWireScreenCast:
    """Continuous in-memory Wayland desktop frame grabber over XDG ScreenCast + PipeWire."""

    def __init__(self, *, max_fps: int = 5) -> None:
        self._max_fps = max(1, int(max_fps))
        self._lock = threading.Lock()
        self._frame_ready = threading.Event()
        self._stop = threading.Event()
        self._conn: Any = None
        self._pw_fd: Any = None
        self._proc: subprocess.Popen[bytes] | None = None
        self._reader: threading.Thread | None = None
        self._latest_bgr: np.ndarray | None = None
        self._width = 0
        self._height = 0
        self._open_stream()

    def _portal_call(
        self,
        method: str,
        signature: str,
        body: tuple[Any, ...],
        *,
        timeout: float = 60.0,
    ) -> tuple[int, dict[str, Any]]:
        from jeepney import DBusAddress, MatchRule, MessageType, new_method_call
        from jeepney.bus_messages import message_bus

        token = f"kk_sc_{uuid.uuid4().hex[:12]}"
        sender = self._conn.unique_name.lstrip(":").replace(".", "_")
        req_path = f"/org/freedesktop/portal/desktop/request/{sender}/{token}"

        rule = MatchRule(
            type="signal",
            interface=_REQ_IFACE,
            member="Response",
            path=req_path,
        )
        self._conn.send_and_get_reply(message_bus.AddMatch(rule), timeout=5.0)
        try:
            opts = dict(body[-1])
            opts["handle_token"] = ("s", token)
            patched = (*body[:-1], opts)

            addr = DBusAddress(_PORTAL_PATH, bus_name=_PORTAL_BUS, interface=_SC_IFACE)
            msg = new_method_call(addr, method, signature, patched)
            self._conn.send_and_get_reply(msg, timeout=10.0)

            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                incoming = self._conn.receive(timeout=max(0.1, deadline - time.monotonic()))
                if (
                    incoming.header.message_type == MessageType.signal
                    and incoming.header.fields.get(1) == req_path
                ):
                    code = int(incoming.body[0])
                    results = incoming.body[1] if len(incoming.body) > 1 else {}
                    unwrapped = {
                        k: (v[1] if isinstance(v, tuple) and len(v) == 2 else v)
                        for k, v in dict(results).items()
                    }
                    return code, unwrapped
            raise TimeoutError(f"XDG ScreenCast.{method} timed out.")
        finally:
            try:
                self._conn.send_and_get_reply(message_bus.RemoveMatch(rule), timeout=2.0)
            except Exception:
                pass

    def _open_stream(self) -> None:
        from jeepney import DBusAddress, new_method_call
        from jeepney.io.blocking import open_dbus_connection

        self._conn = open_dbus_connection(bus="SESSION", enable_fds=True)
        try:
            session_tok = f"kk_sc_s_{uuid.uuid4().hex[:10]}"
            code, res = self._portal_call(
                "CreateSession",
                "a{sv}",
                ({"session_handle_token": ("s", session_tok)},),
            )
            if code != 0 or not res.get("session_handle"):
                raise RuntimeError("XDG ScreenCast CreateSession failed.")
            session_handle = str(res["session_handle"])

            select_opts: dict[str, tuple[str, Any]] = {
                "types": ("u", 1),  # MONITOR
                "multiple": ("b", False),
                "cursor_mode": ("u", 2),  # EMBEDDED
                "persist_mode": ("u", 2),  # Persist across sessions
            }
            saved = _load_restore_token()
            if saved:
                select_opts["restore_token"] = ("s", saved)

            code, _ = self._portal_call("SelectSources", "oa{sv}", (session_handle, select_opts))
            if code != 0:
                raise RuntimeError("XDG ScreenCast SelectSources failed.")

            code, start_res = self._portal_call(
                "Start", "osa{sv}", (session_handle, "", {}), timeout=90.0
            )
            if code != 0:
                raise PermissionError("XDG ScreenCast Start was cancelled or denied.")

            new_token = str(start_res.get("restore_token") or "").strip()
            if new_token:
                _save_restore_token(new_token)

            streams = start_res.get("streams")
            if not isinstance(streams, (list, tuple)) or not streams:
                raise RuntimeError("XDG ScreenCast returned no PipeWire streams.")
            node_id = int(streams[0][0])
            props = streams[0][1] if len(streams[0]) > 1 and isinstance(streams[0][1], dict) else {}
            size = props.get("size")
            if isinstance(size, tuple) and len(size) == 2 and isinstance(size[1], (tuple, list)):
                size = size[1]
            if isinstance(size, (tuple, list)) and len(size) == 2:
                self._width, self._height = int(size[0]), int(size[1])
            else:
                self._width, self._height = 1920, 1080

            addr = DBusAddress(_PORTAL_PATH, bus_name=_PORTAL_BUS, interface=_SC_IFACE)
            fd_msg = new_method_call(addr, "OpenPipeWireRemote", "oa{sv}", (session_handle, {}))
            fd_reply = self._conn.send_and_get_reply(fd_msg, timeout=5.0)
            if not fd_reply.body:
                raise RuntimeError("OpenPipeWireRemote returned no file descriptor.")
            self._pw_fd = fd_reply.body[0]
            raw_fd = self._pw_fd.fileno() if hasattr(self._pw_fd, "fileno") else int(self._pw_fd)

            frame_bytes = self._width * self._height * 3
            cmd = [
                "gst-launch-1.0",
                "-q",
                "pipewiresrc",
                f"fd={raw_fd}",
                f"path={node_id}",
                "do-timestamp=true",
                "!",
                "videorate",
                "drop-only=true",
                f"max-rate={self._max_fps}",
                "!",
                "videoconvert",
                "!",
                f"video/x-raw,format=BGR,width={self._width},height={self._height}",
                "!",
                "fdsink",
                "sync=false",
            ]
            self._proc = subprocess.Popen(
                cmd,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
                bufsize=frame_bytes,
                pass_fds=(raw_fd,),
                preexec_fn=_die_with_parent,
            )
            self._reader = threading.Thread(
                target=self._read_loop,
                args=(frame_bytes,),
                name="keyless-screencast-reader",
                daemon=True,
            )
            self._reader.start()
            logger.info(
                "XDG ScreenCast PipeWire stream active (%dx%d @ <=%d fps, node=%d).",
                self._width,
                self._height,
                self._max_fps,
                node_id,
            )
        except Exception:
            self.close()
            raise

    def _read_loop(self, frame_bytes: int) -> None:
        proc = self._proc
        if proc is None or proc.stdout is None:
            return
        while not self._stop.is_set():
            buf = bytearray()
            while len(buf) < frame_bytes:
                chunk = proc.stdout.read(frame_bytes - len(buf))
                if not chunk:
                    return
                buf.extend(chunk)
            frame = np.frombuffer(buf, dtype=np.uint8).reshape(self._height, self._width, 3).copy()
            with self._lock:
                self._latest_bgr = frame
            self._frame_ready.set()

    @property
    def alive(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    def grab(self, *, timeout: float = 1.5) -> np.ndarray | None:
        """Return a copy of the latest in-memory BGR desktop frame (zero flash)."""
        if not self._frame_ready.is_set():
            self._frame_ready.wait(timeout=timeout)
        with self._lock:
            return None if self._latest_bgr is None else self._latest_bgr.copy()

    def close(self) -> None:
        self._stop.set()
        if self._proc is not None:
            try:
                if self._proc.poll() is None:
                    self._proc.terminate()
                    self._proc.wait(timeout=1.5)
            except Exception:
                try:
                    self._proc.kill()
                except Exception:
                    pass
            self._proc = None
        if self._pw_fd is not None:
            try:
                if hasattr(self._pw_fd, "close"):
                    self._pw_fd.close()
            except Exception:
                pass
            self._pw_fd = None
        if self._conn is not None:
            try:
                self._conn.close()
            except Exception:
                pass
            self._conn = None
