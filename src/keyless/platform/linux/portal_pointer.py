"""Rootless Linux pointer & keyboard backend via `org.freedesktop.portal.RemoteDesktop`.

Requires zero udev rules, zero `sudo`, and zero `input` group membership on
GNOME/KDE/Wayland desktops that ship `xdg-desktop-portal`. Persists the portal
`restore_token` (`persist_mode=2`) under `AppPaths.data_dir` so the OS grant
dialog only appears once.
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

from keyless.config.paths import current_paths
from keyless.platform.keys import linux_button, linux_keycode

logger = logging.getLogger(__name__)

_PORTAL_BUS = "org.freedesktop.portal.Desktop"
_PORTAL_PATH = "/org/freedesktop/portal/desktop"
_RD_IFACE = "org.freedesktop.portal.RemoteDesktop"
_SC_IFACE = "org.freedesktop.portal.ScreenCast"
_REQ_IFACE = "org.freedesktop.portal.Request"
_PROPS_IFACE = "org.freedesktop.DBus.Properties"
_TOKEN_FILENAME = "remote_desktop_token.json"

# RemoteDesktop device bitmask: 1 = KEYBOARD, 2 = POINTER
_DEVICE_KEYBOARD = 1
_DEVICE_POINTER = 2


def portal_remote_desktop_available(*, timeout: float = 0.5) -> bool:
    """Return True if `org.freedesktop.portal.RemoteDesktop` is reachable on the session bus."""
    if not os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        return False
    try:
        from jeepney import DBusAddress, new_method_call
        from jeepney.io.blocking import open_dbus_connection

        conn = open_dbus_connection(bus="SESSION")
        try:
            addr = DBusAddress(_PORTAL_PATH, bus_name=_PORTAL_BUS, interface=_PROPS_IFACE)
            msg = new_method_call(addr, "Get", "ss", (_RD_IFACE, "AvailableDeviceTypes"))
            reply = conn.send_and_get_reply(msg, timeout=timeout)
            if reply.body:
                val = reply.body[0]
                bits = val[1] if isinstance(val, tuple) and len(val) == 2 else int(val)
                return bool(int(bits) & _DEVICE_POINTER)
            return False
        finally:
            conn.close()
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


class PortalPointerBackend:
    """User-space Linux pointer/keyboard backend backed by XDG RemoteDesktop portal."""

    def __init__(self, screen_width: int, screen_height: int) -> None:
        if screen_width <= 1 or screen_height <= 1:
            raise ValueError(f"Invalid screen dimensions: {screen_width}x{screen_height}")
        self.screen_width = int(screen_width)
        self.screen_height = int(screen_height)
        self._io_lock = threading.RLock()
        self._conn: Any = None
        self._session_handle: str = ""
        self._stream_node_id: int | None = None
        self._cur_x = self.screen_width / 2.0
        self._cur_y = self.screen_height / 2.0
        self._open_session()

    def _portal_call(
        self,
        iface: str,
        method: str,
        signature: str,
        body: tuple[Any, ...],
        *,
        timeout: float = 60.0,
    ) -> tuple[int, dict[str, Any]]:
        from jeepney import DBusAddress, MatchRule, MessageType, new_method_call
        from jeepney.bus_messages import message_bus

        token = f"keyless_{uuid.uuid4().hex[:12]}"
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
            # Inject handle_token into the trailing options dict.
            opts = dict(body[-1])
            opts["handle_token"] = ("s", token)
            patched_body = (*body[:-1], opts)

            addr = DBusAddress(_PORTAL_PATH, bus_name=_PORTAL_BUS, interface=iface)
            msg = new_method_call(addr, method, signature, patched_body)
            self._conn.send_and_get_reply(msg, timeout=10.0)

            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                remaining = max(0.1, deadline - time.monotonic())
                incoming = self._conn.receive(timeout=remaining)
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
            raise TimeoutError(f"XDG portal {iface}.{method} timed out.")
        finally:
            try:
                self._conn.send_and_get_reply(message_bus.RemoveMatch(rule), timeout=2.0)
            except Exception:
                pass

    def _open_session(self) -> None:
        from jeepney.io.blocking import open_dbus_connection

        self._conn = open_dbus_connection(bus="SESSION")
        try:
            session_tok = f"keyless_rd_{uuid.uuid4().hex[:10]}"
            code, res = self._portal_call(
                _RD_IFACE,
                "CreateSession",
                "a{sv}",
                ({"session_handle_token": ("s", session_tok)},),
            )
            if code != 0 or not res.get("session_handle"):
                raise PermissionError("RemoteDesktop portal CreateSession was denied or failed.")
            self._session_handle = str(res["session_handle"])

            select_opts: dict[str, tuple[str, Any]] = {
                "types": ("u", _DEVICE_KEYBOARD | _DEVICE_POINTER),
                "persist_mode": ("u", 2),
            }
            saved_token = _load_restore_token()
            if saved_token:
                select_opts["restore_token"] = ("s", saved_token)

            code, _ = self._portal_call(
                _RD_IFACE,
                "SelectDevices",
                "oa{sv}",
                (self._session_handle, select_opts),
            )
            if code != 0:
                raise PermissionError("RemoteDesktop portal SelectDevices failed.")

            # Optionally attach a monitor stream so NotifyPointerMotionAbsolute works.
            try:
                sc_code, _ = self._portal_call(
                    _SC_IFACE,
                    "SelectSources",
                    "oa{sv}",
                    (
                        self._session_handle,
                        {"types": ("u", 1), "multiple": ("b", False)},
                    ),
                    timeout=5.0,
                )
                if sc_code != 0:
                    logger.debug("ScreenCast SelectSources declined (%d); using relative motion.", sc_code)
            except Exception as exc:
                logger.debug("ScreenCast SelectSources unavailable: %s", exc)

            code, start_res = self._portal_call(
                _RD_IFACE,
                "Start",
                "osa{sv}",
                (self._session_handle, "", {}),
                timeout=90.0,
            )
            if code != 0:
                raise PermissionError(
                    "Desktop remote-control permission was denied in the system dialog."
                )

            new_token = str(start_res.get("restore_token") or "").strip()
            if new_token:
                _save_restore_token(new_token)

            streams = start_res.get("streams")
            if isinstance(streams, (list, tuple)) and streams:
                first = streams[0]
                if isinstance(first, (list, tuple)) and first:
                    self._stream_node_id = int(first[0])
            logger.info(
                "XDG RemoteDesktop portal session active (stream=%s).",
                self._stream_node_id,
            )
        except Exception:
            self.close()
            raise

    def _notify(self, method: str, signature: str, body: tuple[Any, ...]) -> None:
        from jeepney import DBusAddress, new_method_call

        addr = DBusAddress(_PORTAL_PATH, bus_name=_PORTAL_BUS, interface=_RD_IFACE)
        msg = new_method_call(addr, method, signature, body)
        self._conn.send_and_get_reply(msg, timeout=2.0)

    def move_absolute(self, x: float, y: float) -> None:
        nx = max(0.0, min(float(self.screen_width - 1), float(x)))
        ny = max(0.0, min(float(self.screen_height - 1), float(y)))
        with self._io_lock:
            if self._stream_node_id is not None:
                self._notify(
                    "NotifyPointerMotionAbsolute",
                    "oa{sv}udd",
                    (self._session_handle, {}, self._stream_node_id, nx, ny),
                )
            else:
                dx = nx - self._cur_x
                dy = ny - self._cur_y
                if abs(dx) > 0.5 or abs(dy) > 0.5:
                    self._notify(
                        "NotifyPointerMotion",
                        "oa{sv}dd",
                        (self._session_handle, {}, dx, dy),
                    )
            self._cur_x = nx
            self._cur_y = ny

    def move_relative(self, dx: float, dy: float) -> None:
        with self._io_lock:
            self._notify(
                "NotifyPointerMotion",
                "oa{sv}dd",
                (self._session_handle, {}, float(dx), float(dy)),
            )
            self._cur_x = max(0.0, min(float(self.screen_width - 1), self._cur_x + float(dx)))
            self._cur_y = max(0.0, min(float(self.screen_height - 1), self._cur_y + float(dy)))

    def click(self, button: int = 1) -> None:
        code = int(linux_button(button))
        with self._io_lock:
            self._notify("NotifyPointerButton", "oa{sv}iu", (self._session_handle, {}, code, 1))
            time.sleep(0.01)
            self._notify("NotifyPointerButton", "oa{sv}iu", (self._session_handle, {}, code, 0))

    def double_click(self, button: int = 1) -> None:
        with self._io_lock:
            self.click(button)
            time.sleep(0.04)
            self.click(button)

    def scroll(self, dy: int = 0, dx: int = 0) -> None:
        with self._io_lock:
            if dy != 0:
                self._notify(
                    "NotifyPointerAxisDiscrete",
                    "oa{sv}ui",
                    (self._session_handle, {}, 0, -int(dy)),
                )
            if dx != 0:
                self._notify(
                    "NotifyPointerAxisDiscrete",
                    "oa{sv}ui",
                    (self._session_handle, {}, 1, int(dx)),
                )

    def key_combo(self, *keys: str) -> None:
        codes = [int(linux_keycode(k)) for k in keys]
        if not codes:
            return
        with self._io_lock:
            if len(codes) > 1:
                for code in codes[:-1]:
                    self._notify("NotifyKeyboardKeycode", "oa{sv}iu", (self._session_handle, {}, code, 1))
                time.sleep(0.015)
            self._notify("NotifyKeyboardKeycode", "oa{sv}iu", (self._session_handle, {}, codes[-1], 1))
            time.sleep(0.02)
            self._notify("NotifyKeyboardKeycode", "oa{sv}iu", (self._session_handle, {}, codes[-1], 0))
            if len(codes) > 1:
                time.sleep(0.01)
                for code in reversed(codes[:-1]):
                    self._notify("NotifyKeyboardKeycode", "oa{sv}iu", (self._session_handle, {}, code, 0))

    def hold_and_tap(
        self,
        hold_key: str,
        tap_key: str,
        count: int = 1,
        tap_delay: float = 0.035,
    ) -> None:
        hold, tap = int(linux_keycode(hold_key)), int(linux_keycode(tap_key))
        taps = max(1, int(count))
        with self._io_lock:
            self._notify("NotifyKeyboardKeycode", "oa{sv}iu", (self._session_handle, {}, hold, 1))
            time.sleep(tap_delay)
            try:
                for _ in range(taps):
                    self._notify("NotifyKeyboardKeycode", "oa{sv}iu", (self._session_handle, {}, tap, 1))
                    time.sleep(0.02)
                    self._notify("NotifyKeyboardKeycode", "oa{sv}iu", (self._session_handle, {}, tap, 0))
                    time.sleep(tap_delay)
            finally:
                self._notify("NotifyKeyboardKeycode", "oa{sv}iu", (self._session_handle, {}, hold, 0))

    def type_text(self, text: str, inter_key_delay: float = 0.003) -> None:
        if not text:
            return
        if not text.isascii() and shutil.which("wl-copy"):
            subprocess.run(["wl-copy", "--", text], check=True)
            time.sleep(0.02)
            self.key_combo("LEFTCTRL", "V")
            return
        from keyless.platform.linux.pointer import _CHAR_KEYMAP

        shift_code = int(linux_keycode("LEFTSHIFT"))
        with self._io_lock:
            for ch in text:
                spec = _CHAR_KEYMAP.get(ch)
                if spec is None:
                    continue
                keycode, needs_shift = spec
                if needs_shift:
                    self._notify("NotifyKeyboardKeycode", "oa{sv}iu", (self._session_handle, {}, shift_code, 1))
                self._notify("NotifyKeyboardKeycode", "oa{sv}iu", (self._session_handle, {}, int(keycode), 1))
                self._notify("NotifyKeyboardKeycode", "oa{sv}iu", (self._session_handle, {}, int(keycode), 0))
                if needs_shift:
                    self._notify("NotifyKeyboardKeycode", "oa{sv}iu", (self._session_handle, {}, shift_code, 0))
                if inter_key_delay > 0:
                    time.sleep(inter_key_delay)

    def close(self) -> None:
        with self._io_lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except Exception:
                    pass
                self._conn = None
            self._session_handle = ""
            self._stream_node_id = None
