"""Contracts shared with the browser extensions: one source tree, one wire format."""

from __future__ import annotations

from pathlib import Path

import pytest

from keyless.browser.bridge_protocol import (
    BridgeCommand,
    CloseTab,
    ExecuteDomAction,
    ExecuteMediaAction,
    GazeUpdate,
    GetActiveTab,
    GetDomCandidates,
    ListTabs,
    NewTab,
    PointerAnchor,
    ScrollDom,
    SwitchTabDirection,
    SwitchTabId,
    encode_command,
)

ROOT = Path(__file__).resolve().parents[2]


def test_both_browser_extensions_share_one_canonical_script_source() -> None:
    canonical = ROOT / "extension"
    for browser in ("chrome_ext", "firefox_ext"):
        dist = ROOT / browser
        assert (dist / "manifest.json").is_file(), f"{browser} is not installable"
        for script in ("background.js", "content_script.js"):
            assert (dist / script).resolve() == (canonical / script).resolve()


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        (GazeUpdate(10.04, 20.06), {"type": "gaze_update", "gaze_x": 10.0, "gaze_y": 20.1, "mon_x": 0, "mon_y": 0, "mon_w": 0, "mon_h": 0}),
        (PointerAnchor(3, 4), {"type": "pointer_anchor", "global_x": 3, "global_y": 4}),
        (GetDomCandidates(1.0, 2.0, 0, 0, 1920, 1080), {"type": "get_dom_candidates", "gaze_x": 1.0, "gaze_y": 2.0, "mon_x": 0, "mon_y": 0, "mon_w": 1920, "mon_h": 1080}),
        (ExecuteDomAction(7, "type_into", "hi", True), {"type": "execute_dom_action", "dom_id": 7, "action": "type_into", "text": "hi", "press_enter": True}),
        (ExecuteMediaAction("play_pause"), {"type": "execute_media_action", "media_action": "play_pause"}),
        (ScrollDom(5.0, 6.0, "up", "normal", "start"), {"type": "scroll_dom", "gaze_x": 5.0, "gaze_y": 6.0, "direction": "up", "amount": "normal", "continuous": "start"}),
        (GetActiveTab(), {"type": "get_active_tab"}),
        (ListTabs(), {"type": "list_tabs"}),
        (SwitchTabDirection("prev"), {"type": "switch_tab", "direction": "prev"}),
        (SwitchTabId(2), {"type": "switch_tab", "tab_id": 2}),
        (NewTab(), {"type": "new_tab"}),
        (CloseTab(), {"type": "close_tab"}),
        (CloseTab(42), {"type": "close_tab", "tab_id": 42}),
    ],
)
def test_every_command_encodes_to_the_extension_wire_shape(
    command: BridgeCommand, expected: dict
) -> None:
    assert encode_command(command) == expected


def test_built_extension_bundles_are_not_older_than_typescript_sources() -> None:
    src_dir = ROOT / "extension" / "src"
    sources = sorted(src_dir.glob("*.ts"))
    assert sources, f"no TypeScript sources in {src_dir}"
    for bundle_name in ("background.js", "content_script.js"):
        bundle = ROOT / "extension" / bundle_name
        assert bundle.is_file(), f"extension/{bundle_name} is missing; run scripts/build-extension.sh"
        built = bundle.stat().st_mtime
        stale = [s.name for s in sources if s.stat().st_mtime > built + 2.0]
        assert not stale, (
            f"extension/{bundle_name} is older than extension/src/{stale}; run scripts/build-extension.sh"
        )


def test_chrome_active_window_uses_browser_dom_scroll_and_close_tab() -> None:
    from dataclasses import dataclass
    from keyless.input.pointer import DryRunPointerBackend
    from keyless.routing.dispatcher import VoiceCommandRouter

    @dataclass
    class _ChromeAx:
        available = True

        def get_active_window_info(self) -> tuple[str, str]:
            return ("Google Chrome", "YouTube")

        def scan_active_window(self, max_nodes: int = 240) -> list[object]:
            return []

    class _FakeBridge:
        is_connected = True
        bound_port = 8765

        def __init__(self) -> None:
            self.scrolled: list[dict[str, object]] = []
            self.closed = 0

        def scroll_page(self, **kwargs: object) -> bool:
            self.scrolled.append(kwargs)
            return True

        def close_active_tab(self, tab_id: int | None = None) -> bool:
            self.closed += 1
            return True

    class _FakeTargeting:
        dom_bridge = None
        desktop_atspi = _ChromeAx()
        screen_w = 1440
        screen_h = 900

        def active_app_name(self) -> str:
            return "Google Chrome"

        def discard_pending(self) -> None:
            return None

        def is_browser_focused(self) -> bool:
            return True

        def monitor_rect(self, x: float, y: float) -> tuple[int, int, int, int]:
            return (0, 0, 1440, 900)

        def resolve(self, req: object, gaze: object, *, has_live_gaze: bool = True) -> list[object]:
            return []

    bridge = _FakeBridge()
    router = VoiceCommandRouter(
        DryRunPointerBackend(1440, 900),
        firefox_bridge=bridge,  # type: ignore[arg-type]
        targeting=_FakeTargeting(),  # type: ignore[arg-type]
    )

    res = router.dispatch("Scroll all the way up.")
    assert res.route == "scroll_dom"
    assert len(bridge.scrolled) == 1 and bridge.scrolled[0]["direction"] == "top"

    close_res = router.dispatch("Close tab.")
    assert close_res.route == "deterministic" and close_res.detail == "close_tab_dom"
    assert bridge.closed == 1
