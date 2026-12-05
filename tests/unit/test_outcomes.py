"""The typed-outcome route contract is exhaustive and every mapped route honours it.

``ROUTE_OUTCOMES`` in :mod:`keyless.ipc.outcomes` is the server-side promise of
the reliability rule: an expected condition is a 200 with a ``state`` from the
``Outcome`` enum, and a 5xx is reserved for programming errors. This module
keeps the mapping exhaustive — a route added under an audited prefix without
declaring its states fails here — and dispatches every mapped route to check
the state it returns is one it declared. It pins no implementation details.
"""

from __future__ import annotations

import threading
from io import BytesIO
from typing import Any

from keyless.core.lifecycle import NullController
from keyless.ipc.http import Request, Response
from keyless.ipc.model_jobs import NullModelService
from keyless.ipc.outcomes import ROUTE_OUTCOMES, Outcome, stateful_routes
from keyless.ipc.routes import ROUTES, find_route


def _route_keys() -> set[tuple[str, str]]:
    return {(route.method, route.path) for route in ROUTES}


def test_mapping_covers_exactly_the_stateful_routes() -> None:
    assert set(ROUTE_OUTCOMES) == stateful_routes(_route_keys())


def test_every_mapped_route_exists_and_declares_nonempty_states() -> None:
    routes = _route_keys()
    for key, states in ROUTE_OUTCOMES.items():
        assert key in routes, key
        assert isinstance(states, frozenset) and states, key
        assert all(isinstance(state, Outcome) for state in states), key


def test_every_outcome_member_is_reachable_from_some_route() -> None:
    mapped = set().union(*ROUTE_OUTCOMES.values())
    assert mapped == set(Outcome)


class _Raw:
    """Just enough of BaseHTTPRequestHandler for Request.body() and the streams."""

    def __init__(self) -> None:
        self.headers: dict[str, str] = {}
        self.rfile = BytesIO(b"")
        self.wfile = BytesIO()


class _StubServer:
    """A control plane with no engine wired: every injected service is absent."""

    def __init__(self) -> None:
        self.gaze_manager = None
        self.model_service = NullModelService()
        self.doctor = None
        self.controller = NullController()
        self.ui_contract_builder = None
        self._event_lock = threading.Lock()
        self._event_streams: set[Any] = set()
        # Zero slots: every stream route answers its typed busy state at once.
        self._MAX_EVENT_STREAMS = 0
        self._events_stop = threading.Event()


def _dispatch(server: _StubServer, method: str, path: str) -> dict[str, object]:
    found = find_route(method, path)
    assert found is not None, (method, path)
    route, params = found
    request = Request(
        server=server,  # type: ignore[arg-type]
        method=method,
        path=path,
        query={},
        params=params,
        raw=_Raw(),
    )
    result = route.handler(request)
    payload = result.payload if isinstance(result, Response) else result
    assert isinstance(payload, dict), (method, path)
    return payload


def test_every_mapped_route_returns_a_state_it_declared() -> None:
    server = _StubServer()
    for (method, path), allowed in ROUTE_OUTCOMES.items():
        expected = {state.value for state in allowed}
        first = _dispatch(server, method, path)
        # Repeated calls are safe: same typed state, no exception, no 5xx.
        second = _dispatch(server, method, path)
        for payload in (first, second):
            state = payload.get("state")
            assert state in expected, (method, path, state)
