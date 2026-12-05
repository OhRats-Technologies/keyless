"""The control-plane route inventory is data, and this test enumerates it.

Adding or removing a route requires updating ``EXPECTED`` deliberately: the
HTTP surface on :8766 is a boundary other shells depend on.
"""

from __future__ import annotations

import re

from keyless.ipc.routes import ROUTES, find_route

EXPECTED = {
    ("GET", "/v1/status"),
    ("GET", "/v1/capabilities"),
    ("GET", "/v1/doctor"),
    ("GET", "/v1/runtime"),
    ("GET", "/v1/commands"),
    ("POST", "/v1/start"),
    ("POST", "/v1/pause"),
    ("POST", "/v1/app/restart"),
    ("GET", "/v1/audio/devices"),
    ("GET", "/v1/cameras/devices"),
    ("GET", "/v1/config"),
    ("GET", "/v1/config/schema"),
    ("POST", "/v1/config"),
    ("GET", "/v1/history"),
    ("POST", "/v1/history/clear"),
    ("GET", "/v1/ui/state"),
    ("POST", "/v1/ui/action"),
    ("GET", "/v1/setup"),
    ("POST", "/v1/setup"),
    ("POST", "/v1/calibrate"),
    ("GET", "/v1/models"),
    ("POST", "/v1/models/download"),
    ("POST", "/v1/models/cancel"),
    ("GET", "/v1/permissions/setup"),
    ("POST", "/v1/permissions/setup/request"),
    ("POST", "/v1/permissions/input"),
    ("GET", "/v1/events"),
    ("GET", "/v1/voice/stream"),
    ("GET", "/v1/gaze/stream"),
    ("GET", "/v1/calibration/stream"),
    ("GET", "/v1/gaze/status"),
    ("POST", "/v1/gaze/start"),
    ("POST", "/v1/gaze/stop"),
    ("POST", "/v1/gaze/reset"),
    ("POST", "/v1/gaze/undo"),
    ("POST", "/v1/gaze/overlay"),
    ("POST", "/v1/gaze/display-mode"),
    ("POST", "/v1/gaze/dev-border"),
    ("GET", "/v1/displays/rig"),
    ("POST", "/v1/displays/rig"),
    ("POST", "/v1/displays/rig/preset"),
    ("GET", "/v1/calibration"),
    ("POST", "/v1/calibration/start"),
    ("POST", "/v1/calibration/viewport"),
    ("POST", "/v1/calibration/cancel"),
    ("POST", "/v1/calibration/forget"),
    ("GET", "/v1/llm/providers"),
    ("POST", "/v1/llm/select"),
    ("GET", "/v1/llm/options"),
    ("POST", "/v1/llm/configure"),
    ("GET", "/v1/sessions"),
    ("GET", "/v1/sessions/recall"),
    ("POST", "/v1/sessions/sample"),
    ("POST", "/v1/sessions/record/start"),
    ("POST", "/v1/sessions/record/stop"),
    ("POST", "/v1/sessions/export"),
    ("GET", "/v1/sessions/{session_id}"),
    ("DELETE", "/v1/sessions/{session_id}"),
    ("GET", "/v1/sessions/{session_id}/blobs/{name}"),
    ("PATCH", "/v1/sessions/{session_id}/events/{index}"),
    ("DELETE", "/v1/sessions/{session_id}/events/{index}"),
    ("GET", "/"),
    ("GET", "/assets/"),
}


def test_every_route_is_in_the_frozen_inventory() -> None:
    actual = {(route.method, route.path) for route in ROUTES}
    assert actual == EXPECTED


def test_no_duplicate_method_and_path() -> None:
    keys = [(route.method, route.path) for route in ROUTES]
    assert len(keys) == len(set(keys))


def test_every_route_matches_its_own_shape() -> None:
    for route in ROUTES:
        sample = _sample(route.path)
        found = find_route(route.method, sample)
        assert found is not None, (route.method, route.path)
        matched, params = found
        assert matched is route
        expected = {"rest"} if route.prefix else set(re.findall(r"\{(\w+)\}", route.path))
        assert set(params) == expected


def test_exact_session_routes_beat_the_parameterised_one() -> None:
    for path in ("/v1/sessions", "/v1/sessions/recall"):
        found = find_route("GET", path)
        assert found is not None and found[0].path == path


def test_methods_are_http_verbs() -> None:
    assert {route.method for route in ROUTES} <= {"GET", "POST", "PATCH", "DELETE"}


def test_unknown_route_and_method_do_not_match() -> None:
    assert find_route("GET", "/v1/nope") is None
    assert find_route("PUT", "/v1/status") is None
    assert find_route("GET", "/v1/status/extra") is None


def _sample(path: str) -> str:
    if path == "/":
        return "/"
    if path == "/assets/":
        return "/assets/app.js"
    return re.sub(r"\{\w+\}", "abc123", path)
