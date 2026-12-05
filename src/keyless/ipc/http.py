"""HTTP request/response primitives shared by the control-plane handlers."""

from __future__ import annotations

import json
import mimetypes
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from keyless.ipc.control import ControlServer


class RequestRejected(Exception):
    """A request that cannot be served as sent; the dispatcher writes the payload."""

    def __init__(self, status: int, payload: dict[str, object]) -> None:
        super().__init__(str(payload.get("error", "")))
        self.status = status
        self.payload = payload


class PatchRejected(RequestRejected):
    """A config patch failed spec validation."""

    def __init__(self, errors: dict[str, str]) -> None:
        super().__init__(400, {"error": "invalid config patch", "errors": errors})
        self.errors = errors


class ActionRejected(RequestRejected):
    """A /v1/ui/action request cannot be executed as sent."""

    def __init__(
        self, message: str, *, status: int = 400, errors: dict[str, str] | None = None
    ) -> None:
        payload: dict[str, object] = {"ok": False, "error": message}
        if errors:
            payload["errors"] = errors
        super().__init__(status, payload)
        self.message = message
        self.errors = errors or {}


@dataclass(frozen=True)
class Response:
    """A fully rendered response body."""

    payload: object = None
    status: int = 200
    body: bytes | None = None
    content_type: str = "application/json"

    @classmethod
    def binary(cls, body: bytes, content_type: str) -> "Response":
        return cls(body=body, content_type=content_type)


@dataclass
class Request:
    """One dispatchable request.

    ``body`` is read lazily so routes that ignore the body never parse it.
    """

    server: "ControlServer"
    method: str
    path: str
    query: dict[str, str]
    params: dict[str, str]
    raw: BaseHTTPRequestHandler
    _body: dict[str, object] | None = None
    _body_read: bool = False

    def body(self) -> dict[str, object]:
        if self._body_read:
            assert self._body is not None
            return self._body
        self._body_read = True
        length = int(self.raw.headers.get("Content-Length", "0") or 0)
        raw = self.raw.rfile.read(length) if length > 0 else b""
        if not raw:
            self._body = {}
            return self._body
        try:
            parsed = json.loads(raw)
        except ValueError as exc:
            raise RequestRejected(400, {"error": "invalid JSON"}) from exc
        if not isinstance(parsed, dict):
            raise RequestRejected(400, {"error": "expected a JSON object"})
        self._body = parsed
        return self._body


def query_first(values: dict[str, list[str]]) -> dict[str, str]:
    return {key: items[0] for key, items in values.items() if items}


def send_json(
    handler: BaseHTTPRequestHandler, payload: object, status: int = 200
) -> None:
    body = json.dumps(payload, default=str).encode()
    _send(handler, status, "application/json", body)


def send_response(handler: BaseHTTPRequestHandler, response: Response) -> None:
    if response.body is not None:
        _send(handler, response.status, response.content_type, response.body)
        return
    send_json(handler, response.payload, response.status)


def _send(
    handler: BaseHTTPRequestHandler, status: int, content_type: str, body: bytes
) -> None:
    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    # Loopback only: always refetch, so a restarted daemon's UI is what the user sees.
    handler.send_header("Cache-Control", "no-cache")
    handler.end_headers()
    handler.wfile.write(body)


def content_type_for(path: Path) -> str:
    guessed, _ = mimetypes.guess_type(path.name)
    ctype = guessed or "application/octet-stream"
    if ctype.startswith("text/") or ctype in (
        "application/javascript",
        "image/svg+xml",
    ):
        ctype = f"{ctype}; charset=utf-8"
    return ctype
