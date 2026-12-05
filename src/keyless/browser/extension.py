"""Locating and installing the Keyless browser extensions into a Playwright session."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import shutil
import socket
import time
from pathlib import Path
from typing import Any

from keyless.config.paths import current_paths

logger = logging.getLogger(__name__)


def pick_free_localhost_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def prefer_system_chrome() -> bool:
    """Use installed Google Chrome unless KEYLESS_BROWSER=firefox or Chrome is absent."""
    if os.environ.get("KEYLESS_BROWSER", "").lower() == "firefox":
        return False
    has_chrome = Path("/Applications/Google Chrome.app").exists() or any(
        shutil.which(n) for n in ("google-chrome", "google-chrome-stable")
    )
    return has_chrome


def firefox_extension_dir(explicit_dir: Path | None = None) -> Path | None:
    """Locate the Keyless Firefox WebExtension directory (`firefox_ext/manifest.json`)."""
    candidates: list[Path] = []
    if explicit_dir is not None:
        candidates.append(explicit_dir)
    candidates.append(Path(__file__).resolve().parents[3] / "firefox_ext")
    candidates.append(Path.cwd() / "firefox_ext")
    candidates.append(current_paths().data_dir / "firefox_ext")
    for cand in candidates:
        if (cand / "manifest.json").is_file():
            return cand.resolve()
    return None


def chrome_extension_dir() -> Path | None:
    for cand in (
        Path(__file__).resolve().parents[3] / "chrome_ext",
        Path.cwd() / "chrome_ext",
        current_paths().data_dir / "chrome_ext",
    ):
        if (cand / "manifest.json").is_file():
            return cand.resolve()
    return None


async def cdp_load_unpacked_extension(port: int, ext_dir: Path) -> tuple[str | None, Any]:
    """Install an unpacked extension into running Chrome via CDP Extensions.loadUnpacked.

    Branded Chrome 137+ ignores --load-extension; this needs --enable-unsafe-extension-debugging.
    """
    import urllib.request

    from websockets.asyncio.client import connect

    def _ws_url() -> str:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version", timeout=3) as r:
            return json.load(r)["webSocketDebuggerUrl"]

    ws_url = await asyncio.to_thread(_ws_url)
    # The extension is unloaded when this CDP connection closes, so the caller keeps it open.
    ws = await connect(ws_url, max_size=None)
    await ws.send(
        json.dumps({"id": 1, "method": "Extensions.loadUnpacked", "params": {"path": str(ext_dir)}})
    )
    while True:
        resp = json.loads(await asyncio.wait_for(ws.recv(), timeout=10))
        if resp.get("id") == 1:
            if "error" in resp:
                logger.warning("Extensions.loadUnpacked failed: %s", resp["error"])
                await ws.close()
                return None, None
            return resp.get("result", {}).get("id"), ws


def _rdp_send(sock: socket.socket, payload: dict[str, Any]) -> None:
    raw = json.dumps(payload).encode("utf-8")
    sock.sendall(f"{len(raw)}:".encode("ascii") + raw)


def _rdp_recv(sock: socket.socket) -> dict[str, Any]:
    header = b""
    while b":" not in header:
        chunk = sock.recv(1)
        if not chunk:
            raise EOFError("Firefox RDP closed before packet header")
        header += chunk
    length = int(header.split(b":", 1)[0])
    body = bytearray()
    while len(body) < length:
        chunk = sock.recv(length - len(body))
        if not chunk:
            raise EOFError("Firefox RDP closed mid-packet")
        body.extend(chunk)
    return json.loads(body.decode("utf-8"))


def install_firefox_temp_addon(
    port: int,
    extension_dir: Path,
    timeout_sec: float = 6.0,
) -> str | None:
    """Install an unpacked Firefox WebExtension via Firefox's local RDP debugger server."""
    deadline = time.monotonic() + timeout_sec
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with socket.create_connection(("127.0.0.1", port), timeout=2.0) as sock:
                sock.settimeout(3.0)
                _rdp_recv(sock)  # initial root greeting
                _rdp_send(sock, {"to": "root", "type": "getRoot"})
                root = _rdp_recv(sock)
                addons_actor = root.get("addonsActor")
                if not addons_actor:
                    raise RuntimeError(f"Firefox RDP missing addonsActor: {root}")
                _rdp_send(
                    sock,
                    {
                        "to": addons_actor,
                        "type": "installTemporaryAddon",
                        "addonPath": str(extension_dir.resolve()),
                    },
                )
                resp = _rdp_recv(sock)
                addon = resp.get("addon") or {}
                if resp.get("error"):
                    raise RuntimeError(f"installTemporaryAddon error: {resp}")
                return str(addon.get("id") or extension_dir.name)
        except Exception as exc:
            last_err = exc
            time.sleep(0.15)
    logger.warning("Could not auto-install Firefox extension from %s: %s", extension_dir, last_err)
    return None


def eval_firefox_chrome_js(port: int, js_expr: str, timeout_sec: float = 3.0) -> Any:
    """Evaluate a privileged browser-chrome JS expression via Firefox's local RDP server."""
    with socket.create_connection(("127.0.0.1", port), timeout=timeout_sec) as sock:
        sock.settimeout(timeout_sec)
        _rdp_recv(sock)  # initial root greeting
        _rdp_send(sock, {"to": "root", "type": "getProcess", "id": 0})
        proc = _rdp_recv(sock)
        desc = (proc.get("processDescriptor") or {}).get("actor")
        if not desc:
            raise RuntimeError(f"Firefox RDP missing processDescriptor: {proc}")
        _rdp_send(sock, {"to": desc, "type": "getTarget"})
        tgt = _rdp_recv(sock)
        console_actor = (tgt.get("process") or {}).get("consoleActor")
        if not console_actor:
            raise RuntimeError(f"Firefox RDP missing consoleActor: {tgt}")
        _rdp_send(sock, {"to": console_actor, "type": "evaluateJSAsync", "text": js_expr})
        for _ in range(15):
            msg = _rdp_recv(sock)
            if msg.get("type") == "evaluationResult":
                return msg.get("result")
    return None
