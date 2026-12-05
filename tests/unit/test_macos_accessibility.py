"""Contract tests for the native macOS AXUIElement accessibility bridge."""

from __future__ import annotations

from dataclasses import dataclass, field

import pytest

from keyless.gaze.candidate_generator import CandidateGenerator
from keyless.platform.macos import accessibility as mac_ax
from keyless.platform.macos.accessibility import MacOSDesktopAccessibilityBridge


@dataclass
class _FakeElem:
    role: str
    title: str = ""
    desc: str = ""
    value: str = ""
    help_text: str = ""
    frame: tuple[int, int, int, int] | None = None
    children: list[int] = field(default_factory=list)


class _FakeAXBackend:
    def __init__(self, tree: dict[int, _FakeElem], *, win_ref: int = 2) -> None:
        self.tree = tree
        self.win_ref = win_ref
        self.retained: dict[int, int] = {}
        self.actions: list[tuple[int, str]] = []
        self.enhanced: list[int] = []

        class _AX:
            def AXUIElementCreateApplication(self_inner, pid: int) -> int:
                return 1

        self.ax = _AX()

    def copy_attr(self, element: int, name: str) -> int | None:
        if element == 1 and name in ("AXFocusedWindow", "AXMainWindow"):
            self.retained[self.win_ref] = self.retained.get(self.win_ref, 0) + 1
            return self.win_ref
        return None

    def get_string(self, element: int, name: str) -> str:
        el = self.tree.get(element)
        if el is None:
            return ""
        return {
            "AXRole": el.role,
            "AXTitle": el.title,
            "AXDescription": el.desc,
            "AXValue": el.value,
            "AXHelp": el.help_text,
        }.get(name, "")

    def get_frame(self, element: int) -> tuple[int, int, int, int] | None:
        el = self.tree.get(element)
        return el.frame if el is not None else None

    def get_children(self, element: int, *, limit: int = 80) -> list[int]:
        el = self.tree.get(element)
        if el is None:
            return []
        kids = el.children[:limit]
        for k in kids:
            self.retained[k] = self.retained.get(k, 0) + 1
        return list(kids)

    def enable_manual_accessibility(self, app_ref: int) -> None:
        self.enhanced.append(app_ref)

    def perform_action(self, element: int, action_name: str) -> bool:
        self.actions.append((element, action_name))
        return action_name == "AXPress"

    def release(self, ref: int | None) -> None:
        if ref and ref in self.retained:
            self.retained[ref] -= 1


def test_unavailable_bridge_returns_empty_and_never_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    backend = _FakeAXBackend({})
    monkeypatch.setattr(mac_ax, "_ax_trusted", lambda prompt=False: False)
    bridge = MacOSDesktopAccessibilityBridge(backend=backend)  # type: ignore[arg-type]
    assert bridge.available is False
    assert bridge.scan_active_window() == []
    assert bridge.invoke("ax-1") is False


def test_scan_invoke_and_candidate_generator_integration(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tree = {
        2: _FakeElem("AXWindow", title="Keyless", frame=(100, 80, 1200, 800), children=[3, 4, 5]),
        3: _FakeElem("AXGroup", frame=(100, 80, 1200, 60), children=[6, 7]),
        4: _FakeElem("AXButton", title="Save Changes", frame=(1040, 740, 150, 40)),
        5: _FakeElem("AXTextField", desc="Search", frame=(290, 200, 380, 36)),
        6: _FakeElem("AXTab", title="Home / X", frame=(395, 86, 140, 30)),
        7: _FakeElem("AXGroup", frame=(500, 500, 20, 20)),  # non-interactive, ignored
    }
    backend = _FakeAXBackend(tree)
    monkeypatch.setattr(mac_ax.sys, "platform", "darwin")
    monkeypatch.setattr(mac_ax, "_ax_trusted", lambda prompt=False: True)
    monkeypatch.setattr(mac_ax, "_frontmost_app", lambda: (4242, "Google Chrome"))

    bridge = MacOSDesktopAccessibilityBridge(backend=backend)  # type: ignore[arg-type]
    assert bridge.available is True
    assert bridge.get_active_window_info() == ("Google Chrome", "Keyless")
    assert bridge.get_active_window_rect() == (100, 80, 1200, 800)

    nodes = bridge.scan_active_window()
    names = [n.name for n in nodes]
    assert names == ["Save Changes", "Search", "Home / X"]
    assert nodes[0].role == "push button"
    assert (nodes[0].cx, nodes[0].cy, nodes[0].w, nodes[0].h) == (1115, 760, 150, 40)
    assert nodes[1].is_editable is True
    assert nodes[2].role == "page tab"

    # Invoke cached node
    assert bridge.invoke(nodes[0].node_id, action="click") is True
    assert backend.actions == [(4, "AXPress")]

    # CandidateGenerator consumes MacOSDesktopAccessibilityBridge cleanly
    gen = CandidateGenerator(ax_bridge=bridge)
    result = gen.generate((0, 0), "google chrome", "hash1", include_null=False)
    assert result.sources["ax"] is True
    assert [c.text for c in result.candidates] == ["Save Changes", "Search", "Home / X"]

    bridge.close()
    assert all(v == 0 for v in backend.retained.values())
