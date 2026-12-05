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
