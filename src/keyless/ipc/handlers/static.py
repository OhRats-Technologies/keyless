"""Static asset handlers for the bundled web UI."""

from __future__ import annotations

from keyless.ipc.http import Request, RequestRejected, Response, content_type_for


def index(request: Request) -> Response:
    return _serve(request, "index.html")


def asset(request: Request) -> Response:
    return _serve(request, request.params["rest"])


def _serve(request: Request, rel_path: str) -> Response:
    static_dir = request.server.static_dir
    if static_dir is None:
        raise RequestRejected(404, {"error": "static ui not available"})
    root = static_dir.resolve()
    clean = "index.html" if rel_path in ("", "/") else rel_path.lstrip("/")
    target = (root / clean).resolve()
    if target != root and root not in target.parents:
        raise RequestRejected(403, {"error": "forbidden"})
    if not target.exists() or not target.is_file():
        raise RequestRejected(404, {"error": f"asset not found: {clean}"})
    return Response.binary(target.read_bytes(), content_type_for(target))
