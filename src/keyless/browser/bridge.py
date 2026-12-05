"""Local WebSocket bridge to the Keyless browser extension (ws://127.0.0.1:8765)."""

from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any, cast

from websockets.asyncio.server import ServerConnection, serve

from keyless.browser.bridge_protocol import (
    BridgeCommand,
    CloseTab,
    BridgeProtocolError,
    CommandResponse,
    DOMCandidate,
    DomAction,
    ExecuteDomAction,
    AgentStatus,
    AgentStop,
    ExecuteMediaAction,
    GazeUpdate,
    GetActiveTab,
    GetDomCandidates,
    ListTabs,
    NewTab,
    PassiveMouseClick,
    PointerAnchor,
    ScrollDom,
    SwitchTabDirection,
    SwitchTabId,
    TabDirection,
    TabInfo,
    decode_event,
    encode_command,
)
from keyless.browser.tab_matching import (
    resolve_tab,
    resolve_tab_url,
)

__all__ = [
    "DOMCandidate",
    "BrowserBridge",
]

logger = logging.getLogger(__name__)


class BrowserBridge:
    """Thread-safe WebSocket server communicating with the browser extension."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 8765,
        on_passive_click: Callable[[int, int], None] | None = None,
        on_agent_stop: Callable[[], None] | None = None,
    ) -> None:
        self.host = host
        self.port = int(port)
        self.bound_port = self.port
        self.is_bound = False
        self.on_passive_click = on_passive_click
        self.on_agent_stop = on_agent_stop
        self._loop = asyncio.new_event_loop()
        self._clients: list[ServerConnection] = []
        self._pending_reqs: dict[str, asyncio.Future[CommandResponse]] = {}
        self._last_gaze_broadcast = 0.0
        self._started = threading.Event()
        self._stop_future: asyncio.Future[None] | None = None
        self._thread = threading.Thread(
            target=self._run_loop,
            name="browser-dom-bridge",
            daemon=True,
        )

    def start(self) -> bool:
        """Start serving; True only when the socket is actually bound."""
        if self._thread.is_alive():
            return self.is_bound
        self._started.clear()
        self._thread.start()
        self._started.wait(timeout=2.0)
        return self.is_bound

    def stop(self) -> None:
        if not self._thread.is_alive():
            return
        if self._loop.is_running() and self._stop_future is not None:
            self._loop.call_soon_threadsafe(
                lambda: None if self._stop_future.done() else self._stop_future.set_result(None)
            )
        self._thread.join(timeout=1.5)

    @property
    def is_connected(self) -> bool:
        return len(self._clients) > 0

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_until_complete(self._serve())
        except Exception as exc:
            logger.warning("BrowserBridge server stopped: %s", exc)
            self._started.set()
        finally:
            self._loop.close()

    async def _serve(self) -> None:
        self._stop_future = self._loop.create_future()
        async with serve(self._handler, self.host, self.port) as server:
            if server.sockets:
                self.bound_port = int(server.sockets[0].getsockname()[1])
                self.is_bound = True
            self._started.set()
            await self._stop_future

    async def _handler(self, websocket: ServerConnection) -> None:
        self._clients.append(websocket)
        logger.info("Browser extension connected (%d active)", len(self._clients))
        try:
            async for raw in websocket:
                try:
                    event = decode_event(json.loads(raw))
                except (ValueError, TypeError):
                    continue
                if isinstance(event, PassiveMouseClick):
                    if self.on_passive_click is not None:
                        try:
                            self.on_passive_click(event.screen_x, event.screen_y)
                        except Exception as exc:
                            logger.debug("passive click callback failed: %s", exc)
                elif isinstance(event, AgentStop):
                    if self.on_agent_stop is not None:
                        try:
                            self.on_agent_stop()
                        except Exception as exc:
                            logger.debug("agent stop callback failed: %s", exc)
                elif isinstance(event, CommandResponse):
                    fut = self._pending_reqs.pop(event.req_id, None)
                    if fut is not None and not fut.done():
                        fut.set_result(event)
        except Exception as exc:
            logger.debug("Browser extension socket closed: %s", exc)
        finally:
            if websocket in self._clients:
                self._clients.remove(websocket)

    async def _send(self, payload: dict[str, Any], timeout: float) -> CommandResponse | None:
        if not self._clients:
            return None
        ws = self._clients[-1]
        if "req_id" not in payload:
            try:
                await ws.send(json.dumps(payload))
                return CommandResponse(req_id="", ok=True)
            except Exception as exc:
                logger.debug("WebSocket send failed: %s", exc)
                if ws in self._clients:
                    self._clients.remove(ws)
                return None

        req_id = str(payload["req_id"])
        fut: asyncio.Future[CommandResponse] = self._loop.create_future()
        self._pending_reqs[req_id] = fut
        try:
            await ws.send(json.dumps(payload))
            return await asyncio.wait_for(fut, timeout=timeout)
        except Exception as exc:
            self._pending_reqs.pop(req_id, None)
            logger.debug("WebSocket command %s failed/timed out: %s", payload.get("type"), exc)
            return None

    async def _request(self, command: BridgeCommand, timeout: float) -> CommandResponse | None:
        return await self._send(encode_command(command, uuid.uuid4().hex), timeout)

    def _request_sync(self, command: BridgeCommand, timeout: float) -> CommandResponse | None:
        if not self.is_connected or not self._loop.is_running():
            return None
        try:
            fut = asyncio.run_coroutine_threadsafe(self._request(command, timeout), self._loop)
            return fut.result(timeout=timeout + 0.1)
        except Exception as exc:
            logger.debug("bridge request %s failed: %s", type(command).__name__, exc)
            return None

    def _notify(self, command: BridgeCommand) -> None:
        if not self.is_connected or not self._loop.is_running():
            return
        asyncio.run_coroutine_threadsafe(self._send(encode_command(command), 0.45), self._loop)

    @staticmethod
    def _data(resp: CommandResponse | None) -> dict[str, Any] | None:
        if resp is None or not resp.ok or resp.data is None:
            return None
        return resp.data

    def request(self, command: BridgeCommand, timeout: float = 2.0) -> dict[str, Any]:
        """Run an agent command and return its typed result; never raises.

        The result always carries ``outcome`` (ok, unchanged, stale_ref, not_found,
        failed, timeout) so callers branch on it instead of parsing errors.
        """
        resp = self._request_sync(command, timeout=timeout)
        if resp is None:
            outcome = "failed" if not self.is_connected else "timeout"
            return {"outcome": outcome, "detail": "extension not reachable"}
        data = dict(resp.data or {})
        if not resp.ok:
            data.setdefault("outcome", "failed")
            data.setdefault("detail", resp.error or "")
        data.setdefault("outcome", "ok")
        return data

    def push_agent_status(self, status: AgentStatus) -> None:
        """Fire-and-forget update for the in-page agent panel."""
        self._notify(status)

    def broadcast_gaze(
        self,
        gaze_x: float,
        gaze_y: float,
        mon_x: int = 0,
        mon_y: int = 0,
        mon_w: int = 0,
        mon_h: int = 0,
    ) -> None:
        """Stream gaze coordinates at ~20Hz so the extension updates the magnetic highlight HUD."""
        now = time.monotonic()
        if not self.is_connected or (now - self._last_gaze_broadcast) < 0.048:
            return
        self._last_gaze_broadcast = now
        self._notify(GazeUpdate(gaze_x, gaze_y, mon_x, mon_y, mon_w, mon_h))

    def send_pointer_anchor(self, global_x: int, global_y: int) -> None:
        """Send a known global pointer position so the extension locks its window origin."""
        self._notify(PointerAnchor(int(global_x), int(global_y)))

    def get_dom_candidates(
        self,
        gaze_x: float,
        gaze_y: float,
        mon_x: int = 0,
        mon_y: int = 0,
        mon_w: int = 0,
        mon_h: int = 0,
    ) -> list[DOMCandidate]:
        """Fetch interactive DOM elements sorted by proximity to the user's gaze."""
        data = self._data(
            self._request_sync(
                GetDomCandidates(gaze_x, gaze_y, mon_x, mon_y, mon_w, mon_h), timeout=0.35
            )
        )
        if data is None:
            return []
        out: list[DOMCandidate] = []
        for c in data.get("candidates", []):
            out.append(
                DOMCandidate(
                    dom_id=int(c["dom_id"]),
                    tag=str(c["tag"]),
                    role=str(c["role"]),
                    primary_label=str(c["primary_label"]),
                    visible_text=str(c["visible_text"]),
                    aria_label=str(c["aria_label"]),
                    icon_hints=str(c["icon_hints"]),
                    aliases=[str(a) for a in c.get("aliases", [])],
                    gaze_dist_px=float(c["gaze_dist_px"]),
                    screen_x=int(c["screen_x"]),
                    screen_y=int(c["screen_y"]),
                    is_editable=bool(c.get("is_editable", False)),
                )
            )
        return out

    def execute_dom_action(
        self,
        dom_id: int,
        action: str = "click",
        text: str = "",
        press_enter: bool = False,
    ) -> tuple[int, int] | None:
        """Trigger a direct DOM click or text entry inside the browser and return its screen (x, y)."""
        data = self._data(
            self._request_sync(
                ExecuteDomAction(dom_id, cast(DomAction, action), text, press_enter), timeout=0.45
            )
        )
        if data is None or not data.get("ok"):
            return None
        return int(data["screen_x"]), int(data["screen_y"])

    def execute_media_action(self, media_action: str) -> bool:
        """Control HTML5 `<video>` / `<audio>` playback in the active tab."""
        data = self._data(
            self._request_sync(ExecuteMediaAction(media_action), timeout=0.35)
        )
        return bool(data and data.get("handled"))

    def scroll_page(
        self,
        gaze_x: float,
        gaze_y: float,
        direction: str = "down",
        amount: str = "normal",
        continuous: str = "",
    ) -> bool:
        """Scroll the DOM container under `(gaze_x, gaze_y)` inside the browser."""
        resp = self._request_sync(ScrollDom(gaze_x, gaze_y, direction, amount, continuous), 0.35)
        if resp is None or not resp.ok:
            return False
        data = resp.data
        if isinstance(data, dict) and "ok" in data:
            return bool(data.get("ok"))
        return True

    def get_active_tab(self) -> TabInfo | None:
        """Return the single active tab in the focused window (Split-View accurate)."""
        data = self._data(self._request_sync(GetActiveTab(), timeout=0.25))
        if data is not None:
            return TabInfo(
                tab_id=int(data["id"]),
                window_id=int(data.get("windowId", 0)),
                index=int(data.get("index", 0)),
                active=True,
                title=str(data.get("title", "")),
                url=str(data.get("url", "")),
            )
        active = [t for t in self.list_tabs() if t.active]
        return active[-1] if active else None

    def list_tabs(self) -> list[TabInfo]:
        """Fetch all open tabs across browser windows."""
        data = self._data(self._request_sync(ListTabs(), timeout=0.35))
        if data is None:
            return []
        return [
            TabInfo(
                tab_id=int(t["id"]),
                window_id=int(t.get("windowId", 0)),
                index=int(t.get("index", 0)),
                active=bool(t.get("active", False)),
                title=str(t.get("title", "")),
                url=str(t.get("url", "")),
            )
            for t in data.get("tabs", [])
        ]

    def switch_tab(self, target: str) -> str | None:
        """Switch tab by direction ('next'/'prev'), ordinal ('1'..'9'), or title/URL query."""
        clean = (target or "").strip().lower()
        if clean in ("next", "prev", "previous"):
            direction = "prev" if clean in ("prev", "previous") else "next"
            resp = self._request_sync(
                SwitchTabDirection(cast(TabDirection, direction)), 0.4
            )
            if resp is not None and resp.ok and resp.data:
                return str(resp.data.get("title") or direction)
            return None

        chosen = resolve_tab(self.list_tabs(), target)
        if chosen is None:
            return None
        resp = self._request_sync(SwitchTabId(chosen.tab_id), 0.4)
        if resp is not None and resp.ok:
            return chosen.title or chosen.url or f"tab {chosen.index + 1}"
        return None

    def new_tab(self, query_or_url: str | None = None) -> bool:
        """Open a new tab (blank, URL, or search query) and focus its window."""
        resp = self._request_sync(NewTab(resolve_tab_url(query_or_url)), 0.4)
        return bool(resp is not None and resp.ok)

    def close_active_tab(self, tab_id: int | None = None) -> bool:
        """Close the active (or specified) browser tab without keystroke injection."""
        resp = self._request_sync(CloseTab(tab_id=tab_id), 0.6)
        return bool(resp is not None and resp.ok)
