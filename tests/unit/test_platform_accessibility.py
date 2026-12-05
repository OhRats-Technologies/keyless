"""AT-SPI model, matcher, facade and worker protocol (no real desktop needed)."""

from __future__ import annotations

from typing import Any

import pytest
from hypothesis import given, strategies as st

from keyless.platform.linux.accessibility import (
    DesktopAccessibleNode,
    LinuxDesktopAccessibilityBridge,
    match_node,
)
from keyless.platform.linux.accessibility.model import query_tokens
from keyless.platform.linux.accessibility.worker import dispatch


def _node(node_id: str, name: str = "", **kwargs: Any) -> DesktopAccessibleNode:
    values = dict(
        node_id=node_id,
        role="push button",
        name=name,
        description="",
        cx=100,
        cy=100,
        w=20,
        h=20,
    )
    values.update(kwargs)
    return DesktopAccessibleNode(**values)


def test_query_tokens_drop_noise_and_expand_ordinals() -> None:
    assert query_tokens("Click the Second result button") == ["2", "result"]
    assert query_tokens("   ") == []
    assert query_tokens("12th item") == ["12"]


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("save", "save"),
        ("Save Button", "save"),
        ("2nd result", "result2"),
        ("open the search box", "search"),
        ("preferences", None),
        ("   ", None),
    ],
)
def test_match_node_table(query: str, expected: str | None) -> None:
    candidates = [
        _node("save", name="Save"),
        _node("result2", name="Result Two", aliases=["result 2", "second result"]),
        _node("ordinal2", name="Details", aliases=["option 2", "2"]),
        _node("search", name="Search", is_editable=True),
    ]
    matched = match_node(candidates, query)
    assert (matched.node_id if matched else None) == expected


def test_match_node_prefers_editable_when_typing() -> None:
    plain = _node("plain", name="Search")
    editable = _node("editable", name="Search", is_editable=True)
    assert match_node([plain, editable], "search", action="click").node_id == "plain"
    assert match_node([plain, editable], "search", action="type").node_id == "editable"


def test_match_node_uses_gaze_as_tie_breaker() -> None:
    far = _node("far", name="Save", cx=900, cy=900)
    near = _node("near", name="Save", cx=110, cy=100)
    assert match_node([far, near], "save", gaze_x=100, gaze_y=100).node_id == "near"


def test_match_node_returns_none_for_empty_input() -> None:
    assert match_node([], "save") is None
    assert match_node([_node("save", name="Save")], " ") is None


@given(
    names=st.lists(st.text(alphabet="abcdefghij ", max_size=12), max_size=8),
    query=st.text(alphabet="abcdefghij ", max_size=12),
    threshold=st.floats(min_value=0.0, max_value=100.0),
)
def test_match_node_always_returns_a_candidate(
    names: list[str], query: str, threshold: float
) -> None:
    nodes = [_node(f"n{index}", name=name) for index, name in enumerate(names)]
    matched = match_node(nodes, query, threshold=threshold)
    assert matched is None or matched in nodes


@given(
    names=st.lists(st.text(alphabet="abc", min_size=1, max_size=8), min_size=1, max_size=6),
    query=st.text(alphabet="abc", min_size=1, max_size=8),
)
def test_lower_threshold_keeps_the_same_best_match(names: list[str], query: str) -> None:
    nodes = [_node(f"n{index}", name=name) for index, name in enumerate(names)]
    strict = match_node(nodes, query, threshold=90.0)
    loose = match_node(nodes, query, threshold=0.0)
    if strict is not None:
        assert loose is strict


class _FakeEngine:
    def __init__(self, nodes: list[DesktopAccessibleNode]) -> None:
        self.nodes = nodes
        self.invocations: list[tuple[str, str]] = []

    def scan_active_window(self, max_nodes: int = 160) -> list[dict[str, Any]]:
        return [
            {
                "node_id": node.node_id,
                "role": node.role,
                "name": node.name,
                "description": node.description,
                "cx": node.cx,
                "cy": node.cy,
                "w": node.w,
                "h": node.h,
                "is_editable": node.is_editable,
                "is_clickable": node.is_clickable,
                "aliases": node.aliases,
                "ordinal": node.ordinal,
            }
            for node in self.nodes
        ]

    def invoke(self, node_id: str, action: str = "click") -> dict[str, Any]:
        self.invocations.append((node_id, action))
        return {"ok": True, "invoked": True}


def _bridge_with(engine: _FakeEngine) -> LinuxDesktopAccessibilityBridge:
    bridge = object.__new__(LinuxDesktopAccessibilityBridge)
    bridge._direct = engine  # type: ignore[assignment]
    bridge._worker = None
    return bridge


def test_bridge_matches_and_invokes_through_the_engine() -> None:
    engine = _FakeEngine([_node("save", name="Save")])
    bridge = _bridge_with(engine)
    assert bridge.available
    matched, invoked = bridge.match_and_execute("save")
    assert matched.node_id == "save"
    assert invoked is True
    assert engine.invocations == [("save", "click")]


def test_bridge_returns_none_when_nothing_matches() -> None:
    bridge = _bridge_with(_FakeEngine([_node("save", name="Save")]))
    assert bridge.match_and_execute("preferences") is None


def test_bridge_available_is_false_without_an_engine() -> None:
    bridge = object.__new__(LinuxDesktopAccessibilityBridge)
    bridge._direct = None
    bridge._worker = None
    assert not bridge.available


class _FakeWorkerEngine:
    def get_active_window_info(self) -> dict[str, str]:
        return {"app_name": "Firefox", "window_title": "Tab"}

    def focus_window(self, target_query: str) -> bool:
        return target_query == "firefox"

    def scan_active_window(self, max_nodes: int = 160) -> list[dict[str, Any]]:
        return [{"node_id": "1", "role": "push button", "name": "Save",
                 "cx": 10, "cy": 10, "w": 8, "h": 8}]

    def invoke(self, node_id: str, action: str = "click") -> dict[str, Any]:
        return {"ok": True, "invoked": node_id == "1"}


@pytest.mark.parametrize(
    ("method", "params"),
    [
        ("ping", {}),
        ("get_active_window_info", {}),
        ("focus_window", {"target_query": "firefox"}),
        ("scan_active_window", {"max_nodes": 5}),
        ("invoke", {"node_id": "1", "action": "click"}),
    ],
)
def test_worker_dispatch_answers_every_protocol_method(
    method: str, params: dict[str, Any]
) -> None:
    response = dispatch(_FakeWorkerEngine(), method, params)
    assert response["ok"] is True
    assert "error" not in response


def test_worker_dispatch_reports_unknown_methods_and_engine_errors() -> None:
    unknown = dispatch(_FakeWorkerEngine(), "dance", {})
    assert unknown["ok"] is False
    assert "Unknown method" in unknown["error"]

    class _Broken(_FakeWorkerEngine):
        def invoke(self, node_id: str, action: str = "click") -> dict[str, Any]:
            raise RuntimeError("atspi died")

    broken = dispatch(_Broken(), "invoke", {"node_id": "1"})
    assert broken["ok"] is False
    assert "atspi died" in broken["error"]
