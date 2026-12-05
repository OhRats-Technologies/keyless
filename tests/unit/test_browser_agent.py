"""Unit tests for Playwright Firefox profile sync, planner adapter, agent loop, and voice routing."""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from typing import Any

from hypothesis import given, settings, strategies as st
from typer.testing import CliRunner

import pytest

from keyless.browser.agent import AgentAction, VoiceBrowserAgent
from keyless.browser.planner import (
    ProviderEndpoint,
    _extract_json_payload,
    build_browser_planner,
)
from keyless.browser.profile_sync import find_default_firefox_profile, sync_firefox_profile
from keyless.browser.session import PageObservation
from keyless.input.pointer import DryRunPointerBackend
from keyless.browser import bridge_protocol as _protocol
from keyless.cli import app
from keyless.models.providers.ollama import OllamaProvider
from keyless.models.providers.openai_compat import OpenAICompatProvider
from keyless.routing.dispatcher import VoiceCommandRouter


def test_find_and_sync_firefox_profile(tmp_path: Path) -> None:
    fx_root = tmp_path / "firefox_root"
    prof = fx_root / "abcd1234.default-release"
    prof.mkdir(parents=True)

    (fx_root / "profiles.ini").write_text(
        "[Install4F96D1932A9F858E]\nDefault=abcd1234.default-release\nLocked=1\n"
    )

    # Create a real SQLite cookies DB in WAL mode
    cookies_db = prof / "cookies.sqlite"
    with sqlite3.connect(cookies_db) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("CREATE TABLE moz_cookies (host TEXT, name TEXT, value TEXT)")
        conn.execute("INSERT INTO moz_cookies VALUES ('youtube.com', 'SID', 'abc123')")
        conn.commit()

    (prof / "logins.json").write_text('{"logins": []}')
    (prof / "prefs.js").write_text('user_pref("test.pref", true);')
    (prof / "parent.lock").write_text("locked")
    storage_dir = prof / "storage" / "default" / "https+++youtube.com"
    storage_dir.mkdir(parents=True)
    (storage_dir / "ls.sqlite").write_bytes(b"data")
    (storage_dir / "session.lock").write_text("skip me")

    found = find_default_firefox_profile(roots=(fx_root,))
    assert found == prof

    dst = tmp_path / "playwright-firefox"
    dst.mkdir()
    (dst / "compatibility.ini").write_text("stale")

    target, copied = sync_firefox_profile(src_profile=found, dst_profile=dst)
    assert target == dst
    assert "cookies.sqlite" in copied
    assert "logins.json" in copied
    assert "storage/" in copied
    assert not (dst / "prefs.js").exists()
    assert not (dst / "parent.lock").exists()
    assert not (dst / "compatibility.ini").exists()
    assert (dst / "storage" / "default" / "https+++youtube.com" / "ls.sqlite").exists()
    assert not (dst / "storage" / "default" / "https+++youtube.com" / "session.lock").exists()

    with sqlite3.connect(dst / "cookies.sqlite") as conn:
        rows = conn.execute("SELECT host, name, value FROM moz_cookies").fetchall()
    assert rows == [("youtube.com", "SID", "abc123")]


def test_planner_routes_text_and_vision_and_self_repairs(monkeypatch) -> None:
    from keyless.browser import planner as planner_mod

    calls: list[tuple[str, str, bool, dict[str, str]]] = []
    text_replies = [
        "not valid json at all",
        '<think>fixed</think>{"thought": "repaired", "tool": "navigate", "url": "https://youtube.com"}',
    ]

    def fake_post(url: str, payload: dict[str, Any], headers: dict[str, str], timeout: float) -> dict[str, Any]:
        if url.endswith("/api/chat"):
            calls.append(("ollama", str(payload["model"]), "images" in payload["messages"][1], headers))
            return {"message": {"content": text_replies.pop(0)}}
        content = payload["messages"][1]["content"]
        has_image = isinstance(content, list) and any(p.get("type") == "image_url" for p in content)
        calls.append(("openai", str(payload["model"]), has_image, headers))
        return {"choices": [{"message": {"content": '{"thought": "saw play button", "tool": "click", "ref": "e7"}'}}]}

    monkeypatch.setattr(planner_mod, "_post_json", fake_post)

    planner = build_browser_planner(
        ProviderEndpoint(kind="ollama", model="qwen2.5:14b", base_url="http://127.0.0.1:11434"),
        ProviderEndpoint(
            kind="openai_compat",
            model="gpt-4o-mini",
            base_url="https://api.example/v1",
            api_key="sk-test",
        ),
    )

    act1 = asyncio.run(planner("sys", "usr", None))
    assert act1.tool == "navigate"
    assert act1.url == "https://youtube.com"
    assert [(kind, model, image) for kind, model, image, _ in calls] == [
        ("ollama", "qwen2.5:14b", False),
        ("ollama", "qwen2.5:14b", False),
    ]
    assert calls[0][3] == {"Content-Type": "application/json"}

    act2 = asyncio.run(planner("sys", "usr", b"\xff\xd8jpeg"))
    assert act2.tool == "click"
    assert act2.ref == "e7"
    assert calls[-1][:3] == ("openai", "gpt-4o-mini", True)
    assert calls[-1][3]["Authorization"] == "Bearer sk-test"


def test_extract_json_payload_strips_think_and_fences() -> None:
    raw = '<think>need to click e2</think>\n```json\n{"thought": "ok", "tool": "click", "ref": "e2"}\n```'
    parsed = json.loads(_extract_json_payload(raw))
    assert parsed["tool"] == "click"
    assert parsed["ref"] == "e2"


class _FakeSession:
    def __init__(self) -> None:
        self.is_running = False
        self.actions: list[tuple[str, Any]] = []

    async def start(self) -> None:
        self.is_running = True

    async def observe(self, max_items: int = 65) -> PageObservation:
        return PageObservation(
            url="https://www.youtube.com/",
            title="YouTube",
            tabs=["0: YouTube"],
            manifest='URL: https://www.youtube.com/\nInteractive Elements:\n  [e1] link "Veritasium"',
            text_excerpt="YouTube Home",
        )

    async def navigate(self, url: str) -> str:
        self.actions.append(("navigate", url))
        return f"Navigated to {url}"

    async def click_ref(self, ref: str, fallback_text: str = "") -> str:
        self.actions.append(("click", ref))
        return f"Clicked [{ref}]"

    async def screenshot_jpeg(self) -> bytes:
        self.actions.append(("screenshot", None))
        return b"\xff\xd8fakejpeg"


def test_voice_browser_agent_multi_step_and_confirm() -> None:
    session = _FakeSession()
    spoken: list[str] = []
    seen_images: list[bool] = []
    plan_seq = [
        AgentAction(thought="need visual", tool="inspect_visual"),
        AgentAction(thought="confirm first", tool="ask_confirm", text="Play this video?"),
        AgentAction(thought="click video", tool="click", ref="e1"),
        AgentAction(thought="finished", tool="done", text="Playing Veritasium."),
    ]
    idx = {"i": 0}

    async def _planner(sys_p: str, usr_p: str, img: bytes | None) -> AgentAction:
        seen_images.append(img is not None)
        act = plan_seq[idx["i"]]
        idx["i"] += 1
        return act

    agent = VoiceBrowserAgent(session, planner=_planner, speak=spoken.append)  # type: ignore[arg-type]

    async def _run() -> str:
        task = asyncio.create_task(agent.run_goal("play veritasium"))
        while not agent.awaiting_confirmation:
            await asyncio.sleep(0.01)
        agent.resolve_confirmation(True)
        return await task

    result = asyncio.run(_run())
    assert result == "Playing Veritasium."
    assert seen_images == [False, True, False, False]
    assert ("screenshot", None) in session.actions
    assert ("click", "e1") in session.actions
    assert any("Play this video?" in s for s in spoken)
    assert spoken[-1] == "Playing Veritasium."


def test_browser_agent_executes_explicit_form_controls() -> None:
    from keyless.browser.agent import _is_single_action_goal

    assert _is_single_action_goal("check remember me")
    assert _is_single_action_goal("choose English")
    assert not _is_single_action_goal("check remember me and submit")

    class _FormSession(_FakeSession):
        async def select_option(self, ref: str, option: str) -> str:
            self.actions.append(("select_option", (ref, option)))
            return f"Selected {option}"

        async def set_checked(self, ref: str, checked: bool = True) -> str:
            self.actions.append(("set_checked", (ref, checked)))
            return f"Set {ref} to {checked}"

    session = _FormSession()
    agent = VoiceBrowserAgent(session, planner=lambda *_: None)  # type: ignore[arg-type]

    async def _run() -> tuple[str, str]:
        selected = await agent._execute_tool(
            AgentAction(tool="select_option", ref="e4", text="English")
        )
        checked = await agent._execute_tool(
            AgentAction(tool="set_checked", ref="e8", checked=False)
        )
        return selected, checked

    assert asyncio.run(_run()) == ("Selected English", "Set e8 to False")
    assert session.actions == [
        ("select_option", ("e4", "English")),
        ("set_checked", ("e8", False)),
    ]


def test_playwright_session_selects_dropdowns_and_sets_check_state() -> None:
    from keyless.browser.session import PlaywrightFirefoxSession

    class _Control:
        def __init__(self, ref: str) -> None:
            self.ref = ref
            self.selected: list[str] = []
            self.check_calls = 0
            self.click_calls = 0

        @property
        def first(self) -> _Control:
            return self

        async def count(self) -> int:
            return 1

        def locator(self, _selector: str) -> _Control:
            return self

        async def evaluate_all(self, _script: str) -> list[dict[str, str]]:
            return [
                {"label": "English (US)", "value": "en-US"},
                {"label": "English (UK)", "value": "en-GB"},
            ]

        async def evaluate(self, _script: str) -> bool:
            return self.ref == "e2"

        async def select_option(self, *, value: str, timeout: int) -> None:
            assert timeout == 4000
            self.selected.append(value)

        async def get_attribute(self, name: str) -> str | None:
            if name == "role":
                return "switch" if self.ref == "e3" else None
            if name == "aria-checked":
                return "true" if self.ref == "e3" else None
            return None

        async def check(self, *, timeout: int) -> None:
            assert timeout == 4000
            self.check_calls += 1

        async def uncheck(self, *, timeout: int) -> None:
            assert timeout == 4000
            self.check_calls -= 1

        async def click(self, *, timeout: int) -> None:
            assert timeout == 4000
            self.click_calls += 1

    class _Page:
        def __init__(self) -> None:
            self.controls: dict[str, _Control] = {}

        def locator(self, selector: str) -> _Control:
            ref = selector.split('"')[1]
            return self.controls.setdefault(ref, _Control(ref))

    page = _Page()

    class _Session(PlaywrightFirefoxSession):
        async def get_active_page(self) -> _Page:
            return page

    session = _Session(auto_seed_on_first_run=False)

    async def _run() -> tuple[str, str, str]:
        selected = await session.select_option("e1", "English (US)")
        checked = await session.set_checked("e2", True)
        switched_off = await session.set_checked("e3", False)
        return selected, checked, switched_off

    assert asyncio.run(_run()) == (
        "Selected 'English (US)' in [e1]",
        "Set [e2] to checked",
        "Set [e3] to unchecked",
    )
    assert page.controls["e1"].selected == ["en-US"]
    assert page.controls["e2"].check_calls == 1
    assert page.controls["e3"].click_calls == 1


def test_dispatcher_routes_browser_confirm_gaze_scroll_fast_and_goals() -> None:
    class _FakeAgent:
        is_running = False
        awaiting_confirmation = False

    class _FakeBrowserSession:
        is_running = True

    class _FakeRuntime:
        def __init__(self) -> None:
            self.session = _FakeBrowserSession()
            self.agent = _FakeAgent()
            self.scroll_calls: list[dict[str, Any]] = []
            self.fast_calls: list[tuple[str, Any]] = []
            self.goals: list[str] = []
            self.confirms: list[bool] = []
            self.cancelled = False

        def scroll_at_gaze(self, **kwargs: Any) -> bool:
            self.scroll_calls.append(kwargs)
            return True

        def run_fast_action(self, action_name: str, arg: Any = None) -> bool:
            self.fast_calls.append((action_name, arg))
            return True

        def submit_goal(self, transcript: str) -> None:
            self.goals.append(transcript)

        def confirm(self, approved: bool) -> None:
            self.confirms.append(approved)

        def cancel(self) -> None:
            self.cancelled = True

    ptr = DryRunPointerBackend(1920, 1080)
    rt = _FakeRuntime()
    router = VoiceCommandRouter(
        pointer=ptr,
        gaze_provider=lambda: (420.0, 610.0),
        browser_runtime=rt,  # type: ignore[arg-type]
    )

    # 1. Passive gaze scroll never moves OS pointer
    res_scroll = router.dispatch("scroll down")
    assert res_scroll.route == "browser_scroll"
    assert rt.scroll_calls[-1]["gaze_x"] == 420.0
    assert rt.scroll_calls[-1]["gaze_y"] == 610.0
    assert ptr.last_abs is None

    # 2. Zero-LLM fast reflexes
    assert router.dispatch("pause video").route == "browser_fast"
    assert rt.fast_calls[-1] == ("media_key", "k")
    assert router.dispatch("tab 2").route == "browser_fast"
    assert rt.fast_calls[-1] == ("switch_tab", 1)
    assert router.dispatch("reload page").route == "browser_fast"
    assert rt.fast_calls[-1] == ("reload", None)

    # 3. Explicit browse goal & in-browser click goal
    assert router.dispatch("open youtube and play veritasium").route == "browser_agent"
    assert rt.goals[-1] == "open youtube and play veritasium"
    assert router.dispatch("click the quantum computing video").route == "browser_agent"
    assert rt.goals[-1] == "click the quantum computing video"
    assert router.dispatch("check remember me").route == "browser_agent"
    assert router.dispatch("choose quarterly in billing cycle").route == "browser_agent"

    # 4. Non-browser OS command still falls through cleanly
    res_os = router.dispatch("open app terminal")
    assert res_os.route == "os_window_switch"

    # 5. Confirmation & barge-in
    rt.agent.awaiting_confirmation = True
    assert router.dispatch("confirm").route == "browser_confirm"
    assert rt.confirms == [True]
    rt.agent.awaiting_confirmation = False

    rt.agent.is_running = True
    assert router.dispatch("stop").route == "browser_cancel"
    assert rt.cancelled is True


def test_cli_browser_sync_command(tmp_path: Path) -> None:
    src = tmp_path / "src_fx"
    src.mkdir()
    with sqlite3.connect(src / "cookies.sqlite") as conn:
        conn.execute("CREATE TABLE t (k TEXT)")
        conn.commit()
    dst = tmp_path / "dst_fx"

    runner = CliRunner()
    res = runner.invoke(app, ["browser-sync", "--profile", str(src), "--dest", str(dst)])
    assert res.exit_code == 0, res.output
    assert (dst / "cookies.sqlite").exists()


def test_bare_click_with_dom_candidate_and_filler_prefixed_browser_commands() -> None:
    from keyless.platform.keys import BUTTON_LEFT
    from keyless.browser.bridge import DOMCandidate

    class _FakeBridge:
        is_connected = True

        def __init__(self) -> None:
            self.clicked: list[int] = []

        def get_dom_candidates(self, *_args: Any) -> list[DOMCandidate]:
            return [
                DOMCandidate(
                    dom_id=42,
                    tag="button",
                    role="button",
                    primary_label="Play",
                    visible_text="Play",
                    aria_label="Play",
                    icon_hints="",
                    aliases=[],
                    gaze_dist_px=12.0,
                    screen_x=500,
                    screen_y=300,
                )
            ]

        def click_candidate(self, dom_id: int, action: str = "click") -> bool:
            self.clicked.append(dom_id)
            return True

    ptr = DryRunPointerBackend(1920, 1080)
    fb = _FakeBridge()
    router = VoiceCommandRouter(
        pointer=ptr,
        gaze_provider=lambda: (505.0, 305.0),
        firefox_bridge=fb,  # type: ignore[arg-type]
    )
    res = router.dispatch("Click.")
    assert res.route == "deterministic"
    assert fb.clicked == [42]

    # Bare "Click." without Firefox bridge falls back to standard left click
    ptr2 = DryRunPointerBackend(1920, 1080)
    router2 = VoiceCommandRouter(pointer=ptr2)
    res2 = router2.dispatch("Click.")
    assert res2.route == "deterministic"
    assert ptr2.clicks[-1] == BUTTON_LEFT  # keyless.platform.keys abstract id, mapped to ecodes.BTN_LEFT by real backends

    # Filler words ("Uh scroll down.", "Can you find me a video about GTA 6") route to browser
    class _FakeAgent:
        is_running = False
        awaiting_confirmation = False

    class _FakeBrowserSession:
        is_running = True

    class _FakeRuntime:
        def __init__(self) -> None:
            self.session = _FakeBrowserSession()
            self.agent = _FakeAgent()
            self.scroll_calls: list[dict[str, Any]] = []
            self.goals: list[str] = []

        def scroll_at_gaze(self, **kwargs: Any) -> bool:
            self.scroll_calls.append(kwargs)
            return True

        def submit_goal(self, transcript: str) -> None:
            self.goals.append(transcript)

    rt = _FakeRuntime()
    ptr3 = DryRunPointerBackend(1920, 1080)
    router3 = VoiceCommandRouter(
        pointer=ptr3,
        gaze_provider=lambda: (300.0, 400.0),
        browser_runtime=rt,  # type: ignore[arg-type]
    )
    assert router3.dispatch("Uh scroll down.").route == "browser_scroll"
    assert router3.dispatch("Can you find me a video about GTA 6").route == "browser_agent"
    assert router3.dispatch("Uh open Gemini.").route == "browser_agent"
    assert router3.dispatch("Show me GTA 6 trailer").route == "browser_agent"
    assert router3.dispatch("Check the weather in Toronto").route == "browser_agent"
    assert router3.dispatch("Playwright write hello world").route == "browser_agent"
    assert router3.dispatch("Type GTA 6 in the search box").route == "browser_agent"

    # Plain "Type ..." MUST fall through to system-wide OS typing even when Playwright is running
    res_type = router3.dispatch("Type that didn't work.")
    assert res_type.route == "type"
    assert ptr3.typed_texts[-1] == "that didn't work."

    res_uh_type = router3.dispatch("Uh, type hello world")
    assert res_uh_type.route == "type"
    assert ptr3.typed_texts[-1] == "hello world"


def test_theater_mode_fast_reflex_barge_in_and_loop_guards() -> None:
    # 1. Single-action goal ("Press subscribe") executes ONCE and stops immediately
    session1 = _FakeSession()
    calls1 = {"n": 0}

    async def _always_click(_s: str, _u: str, _i: bytes | None) -> AgentAction:
        calls1["n"] += 1
        return AgentAction(thought="click", tool="click", ref="e37")

    agent1 = VoiceBrowserAgent(session1, planner=_always_click, max_steps=10)  # type: ignore[arg-type]
    asyncio.run(agent1.run_goal("Press subscribe"))
    assert calls1["n"] == 1
    assert session1.actions == [("click", "e37")]

    # 2. Multi-step goal with A->B->A toggle oscillation trips loop guard instead of looping 10x
    session2 = _FakeSession()
    seq = ["e37", "e17", "e37", "e17", "e37"]
    idx = {"i": 0}

    async def _oscillate(_s: str, _u: str, _i: bytes | None) -> AgentAction:
        ref = seq[idx["i"]]
        idx["i"] += 1
        return AgentAction(thought="toggle", tool="click", ref=ref)

    agent2 = VoiceBrowserAgent(session2, planner=_oscillate, max_steps=10)  # type: ignore[arg-type]
    res_msg = asyncio.run(agent2.run_goal("Open settings and toggle view"))
    assert "Stopped repeating" in res_msg
    assert len(session2.actions) == 2

    # 3. Theater mode fast reflex + "Uh stop pressing T." barge-in
    class _FakeAgent:
        is_running = False
        awaiting_confirmation = False

    class _FakeBrowserSession:
        is_running = True

    class _FakeRuntime:
        def __init__(self) -> None:
            self.session = _FakeBrowserSession()
            self.agent = _FakeAgent()
            self.fast_calls: list[tuple[str, Any]] = []
            self.cancelled = False

        def run_fast_action(self, action_name: str, arg: Any = None) -> bool:
            self.fast_calls.append((action_name, arg))
            return True

        def cancel(self) -> None:
            self.cancelled = True

    rt = _FakeRuntime()
    router = VoiceCommandRouter(
        pointer=DryRunPointerBackend(1920, 1080),
        browser_runtime=rt,  # type: ignore[arg-type]
    )
    for phrase in ("Press theater mode.", "Enter theatre mode", "theater mode"):
        res = router.dispatch(phrase)
        assert res.route == "browser_fast"
        assert rt.fast_calls[-1] == ("media_key", "t")

    rt.agent.is_running = True
    res_stop = router.dispatch("Uh stop pressing T.")
    assert res_stop.route == "browser_cancel"
    assert rt.cancelled is True


def test_window_split_snap_super_arrow_keys() -> None:
    from keyless.voice.active_listener import _VALID_COMMAND_PREFIXES

    ptr = DryRunPointerBackend(1920, 1080)
    router = VoiceCommandRouter(pointer=ptr)

    cases = [
        ("Move window left", ("LEFTMETA", "LEFT"), "window_snap_left"),
        ("Move the window to the right.", ("LEFTMETA", "RIGHT"), "window_snap_right"),
        ("Snap window left", ("LEFTMETA", "LEFT"), "window_snap_left"),
        ("Split right", ("LEFTMETA", "RIGHT"), "window_snap_right"),
        ("Tile window left", ("LEFTMETA", "LEFT"), "window_snap_left"),
        ("Move window up", ("LEFTMETA", "UP"), "window_snap_up"),
        ("Restore window", ("LEFTMETA", "DOWN"), "window_snap_down"),
    ]
    for phrase, expected_combo, expected_detail in cases:
        assert phrase.lower().rstrip(".").startswith(_VALID_COMMAND_PREFIXES)
        res = router.dispatch(phrase)
        assert res.route == "deterministic"
        assert res.detail == expected_detail
        assert ptr.combos[-1] == expected_combo


def test_window_focus_uses_wayland_accessibility_before_overview() -> None:
    class _DesktopBridge:
        available = True

        def __init__(self) -> None:
            self.targets: list[str] = []

        def focus_window(self, target: str) -> bool:
            self.targets.append(target)
            return True

    class _FakeClicker:
        def __init__(self, bridge: _DesktopBridge) -> None:
            self.desktop_atspi = bridge
            self.firefox_bridge = None

        def clear_pending_snapshot(self) -> None:
            pass

    bridge = _DesktopBridge()
    pointer = DryRunPointerBackend(1920, 1080)
    router = VoiceCommandRouter(
        pointer=pointer,
        gaze_vlm_clicker=_FakeClicker(bridge),  # type: ignore[arg-type]
    )
    result = router.dispatch("focus Firefox")

    assert result.route == "os_window_switch"
    assert bridge.targets == ["firefox"]
    assert pointer.combos == []
    assert pointer.typed_texts == []


def test_atspi_focus_window_matches_app_or_title() -> None:
    from keyless.platform.linux.accessibility import AtspiDirectEngine

    class _State:
        def contains(self, _state: object) -> bool:
            return True

    class _WindowInterface:
        def __init__(self) -> None:
            self.activated = False

        def activate(self) -> bool:
            self.activated = True
            return True

    class _Window:
        def __init__(self, title: str) -> None:
            self.title = title
            self.interface = _WindowInterface()

        def get_state_set(self) -> _State:
            return _State()

        def get_name(self) -> str:
            return self.title

        def get_window_iface(self) -> _WindowInterface:
            return self.interface

    class _App:
        def __init__(self, name: str, windows: list[_Window]) -> None:
            self.name = name
            self.windows = windows

        def get_name(self) -> str:
            return self.name

        def get_child_count(self) -> int:
            return len(self.windows)

        def get_child_at_index(self, index: int) -> _Window:
            return self.windows[index]

    class _Desktop:
        def __init__(self, apps: list[_App]) -> None:
            self.apps = apps

        def get_child_count(self) -> int:
            return len(self.apps)

        def get_child_at_index(self, index: int) -> _App:
            return self.apps[index]

    target_window = _Window("Keyless - Mozilla Firefox")
    desktop = _Desktop([_App("Firefox", [target_window])])

    class _Atspi:
        StateType = type("StateType", (), {"SHOWING": object()})

        @staticmethod
        def get_desktop(_index: int) -> _Desktop:
            return desktop

    engine = object.__new__(AtspiDirectEngine)
    engine._Atspi = _Atspi

    assert engine.focus_window("firefox")
    assert target_window.interface.activated
    assert not engine.focus_window("unrelated application")


def test_split_view_active_page_picks_only_focused_tab() -> None:
    from keyless.browser.session import PlaywrightFirefoxSession

    class _FakePage:
        def __init__(self, title: str, focused: bool, last_focus: float, url: str = "") -> None:
            self.title = title
            self.focused = focused
            self.last_focus = last_focus
            self.url = url

        def is_closed(self) -> bool:
            return False

        async def evaluate(self, _script: str) -> dict[str, Any]:
            return {
                "vis": True,
                "focused": self.focused,
                "lastFocus": self.last_focus,
                "title": self.title,
            }

    class _FakeContext:
        def __init__(self, pages: list[_FakePage]) -> None:
            self.pages = pages

    yt = _FakePage("Cyberpunk 2077 - YouTube", focused=True, last_focus=200.0, url="https://www.youtube.com/watch?v=123")
    gemini = _FakePage("Gemini", focused=False, last_focus=100.0, url="https://gemini.google.com/app")

    sess = PlaywrightFirefoxSession(auto_seed_on_first_run=False)
    sess._context = _FakeContext([yt, gemini])  # type: ignore[assignment]

    # 0. Ground-truth active_tab_url from firefox_ext overrides even stale document.hasFocus()
    sess.active_tab_url = "https://gemini.google.com/app"
    picked0 = asyncio.run(sess.get_active_page())
    assert picked0 is gemini
    sess.active_tab_url = ""

    # 1. Even though Gemini is last in context.pages and both are visible (Split View),
    #    get_active_page() picks YouTube because document.hasFocus() is True.
    picked = asyncio.run(sess.get_active_page())
    assert picked is yt

    # 2. When neither has document focus (e.g. address bar focused), active_window_title breaks the tie
    yt.focused = False
    gemini.last_focus = 300.0
    sess.active_window_title = "Cyberpunk 2077 - YouTube — Mozilla Firefox"
    picked2 = asyncio.run(sess.get_active_page())
    assert picked2 is yt

    # 3. With no window title, most recent __kkLastFocusAt wins
    sess.active_window_title = ""
    picked3 = asyncio.run(sess.get_active_page())
    assert picked3 is gemini


def test_split_view_voice_commands_route_to_fast_reflex() -> None:
    from keyless.voice.active_listener import _VALID_COMMAND_PREFIXES

    class _FakeAgent:
        is_running = False
        awaiting_confirmation = False

    class _FakeBrowserSession:
        is_running = True

    class _FakeRuntime:
        def __init__(self) -> None:
            self.session = _FakeBrowserSession()
            self.agent = _FakeAgent()
            self.fast_calls: list[tuple[str, Any]] = []

        def run_fast_action(self, action_name: str, arg: Any = None) -> bool:
            self.fast_calls.append((action_name, arg))
            return True

    rt = _FakeRuntime()
    router = VoiceCommandRouter(
        pointer=DryRunPointerBackend(1920, 1080),
        browser_runtime=rt,  # type: ignore[arg-type]
    )
    cases = [
        ("Split view", "add"),
        ("Open split view", "add"),
        ("Unsplit", "separate"),
        ("Exit split view", "separate"),
        ("Swap split view", "reverse"),
        ("Left pane", "left"),
        ("Right pane", "right"),
        ("Switch split", "switch"),
    ]
    for phrase, expected_arg in cases:
        assert phrase.lower().startswith(_VALID_COMMAND_PREFIXES)
        res = router.dispatch(phrase)
        assert res.route == "browser_fast"
        assert rt.fast_calls[-1] == ("split_view", expected_arg)






_COORD = st.floats(
    min_value=-10_000.0,
    max_value=10_000.0,
    allow_nan=False,
    allow_infinity=False,
).map(lambda value: round(value, 1))
_GEOMETRY = st.integers(min_value=0, max_value=20_000)

_BRIDGE_COMMANDS = st.one_of(
    st.builds(
        _protocol.GazeUpdate, _COORD, _COORD, _GEOMETRY, _GEOMETRY, _GEOMETRY, _GEOMETRY
    ),
    st.builds(_protocol.PointerAnchor, _GEOMETRY, _GEOMETRY),
    st.builds(
        _protocol.GetDomCandidates, _COORD, _COORD, _GEOMETRY, _GEOMETRY, _GEOMETRY, _GEOMETRY
    ),
    st.builds(
        _protocol.ExecuteDomAction,
        st.integers(min_value=0, max_value=10_000),
        st.sampled_from(["click", "double_click", "type_into", "focus", "hover"]),
        st.text(),
        st.booleans(),
    ),
    st.builds(
        _protocol.ExecuteMediaAction,
        st.sampled_from(["play", "pause", "resume", "mute", "unmute", "fullscreen"]),
    ),
    st.builds(
        _protocol.ScrollDom,
        _COORD,
        _COORD,
        st.sampled_from(["up", "down", "left", "right", "top", "bottom"]),
        st.sampled_from(["small", "normal", "large"]),
        st.sampled_from(["", "start", "stop", "faster", "slower"]),
    ),
    st.just(_protocol.GetActiveTab()),
    st.just(_protocol.ListTabs()),
    st.builds(_protocol.SwitchTabDirection, st.sampled_from(["next", "prev"])),
    st.builds(_protocol.SwitchTabId, st.integers(min_value=0, max_value=10_000)),
    st.builds(
        _protocol.NewTab,
        st.one_of(
            st.none(),
            st.sampled_from(
                [
                    "https://example.com",
                    "https://www.google.com/search?q=a+b",
                    "http://127.0.0.1:8766/v1/status",
                ]
            ),
        ),
    ),
)

_BRIDGE_EVENTS = st.one_of(
    st.builds(
        _protocol.CommandResponse,
        st.uuids().map(str),
        st.booleans(),
        st.one_of(
            st.none(),
            st.dictionaries(
                st.text(min_size=1),
                st.one_of(st.integers(), st.text(), st.booleans(), st.none()),
            ),
        ),
        st.one_of(st.none(), st.text()),
    ),
    st.builds(_protocol.PassiveMouseClick, _GEOMETRY, _GEOMETRY),
)


@settings(max_examples=200)
@given(command=_BRIDGE_COMMANDS)
def test_bridge_command_json_round_trip(command: Any) -> None:
    req_id = None if isinstance(command, (_protocol.GazeUpdate, _protocol.PointerAnchor)) else "req-1"
    wire = json.loads(json.dumps(_protocol.encode_command(command, req_id)))
    if req_id is not None:
        assert wire["req_id"] == req_id
    assert _protocol.decode_command(wire) == command


@settings(max_examples=100)
@given(event=_BRIDGE_EVENTS)
def test_bridge_event_json_round_trip(event: Any) -> None:
    wire = json.loads(json.dumps(_protocol.encode_event(event)))
    assert _protocol.decode_event(wire) == event


def test_bridge_protocol_rejects_unknown_and_malformed_messages() -> None:
    with pytest.raises(_protocol.BridgeProtocolError):
        _protocol.decode_command({"type": "teleport"})
    with pytest.raises(_protocol.BridgeProtocolError):
        _protocol.decode_command({"type": "execute_dom_action", "action": "click"})
    with pytest.raises(_protocol.BridgeProtocolError):
        _protocol.decode_command(
            {"type": "execute_dom_action", "dom_id": 1, "action": "explode"}
        )
    with pytest.raises(_protocol.BridgeProtocolError):
        _protocol.encode_command(_protocol.GazeUpdate(1.0, 2.0), req_id="nope")
    assert _protocol.decode_event({"type": "something_else"}) is None
    assert _protocol.decode_event({"type": "passive_mouse_click"}) is None


def test_resolve_tab_by_ordinal_and_title() -> None:
    from keyless.browser.bridge_protocol import TabInfo
    from keyless.browser.dom_matching import resolve_tab, resolve_tab_url

    tabs = [
        TabInfo(1, 10, 0, True, "Cyberpunk 2077 - YouTube", "https://www.youtube.com/watch?v=1"),
        TabInfo(2, 10, 1, False, "Gemini", "https://gemini.google.com/app"),
        TabInfo(3, 10, 2, False, "Weather", "https://weather.com"),
    ]
    assert resolve_tab(tabs, "second").tab_id == 2
    assert resolve_tab(tabs, "gemini").tab_id == 2
    assert resolve_tab(tabs, "last").tab_id == 3
    assert resolve_tab(tabs, "99") is None
    assert resolve_tab_url("example.com") == "https://example.com"
    assert resolve_tab_url("boston weather").startswith("https://www.google.com/search?q=")
    assert resolve_tab_url("https://already.example") == "https://already.example"
    assert resolve_tab_url("  ") is None


def test_every_bridge_command_variant_round_trips() -> None:
    import typing

    samples = [
        _protocol.GazeUpdate(10.5, 20.5, 0, 0, 1920, 1080),
        _protocol.PointerAnchor(100, 200),
        _protocol.GetDomCandidates(10.5, 20.5),
        _protocol.ExecuteDomAction(7, "type_into", "hello", True),
        _protocol.ExecuteMediaAction("pause"),
        _protocol.ScrollDom(10.5, 20.5, "down", "large", "start"),
        _protocol.GetActiveTab(),
        _protocol.ListTabs(),
        _protocol.SwitchTabDirection("next"),
        _protocol.SwitchTabId(4),
        _protocol.NewTab("https://example.com"),
    ]
    variants = set(typing.get_args(_protocol.BridgeCommand))
    assert {type(sample) for sample in samples} == variants

    expected_keys = {
        _protocol.GazeUpdate: {"type", "gaze_x", "gaze_y", "mon_x", "mon_y", "mon_w", "mon_h"},
        _protocol.PointerAnchor: {"type", "global_x", "global_y"},
        _protocol.GetDomCandidates: {
            "type", "gaze_x", "gaze_y", "mon_x", "mon_y", "mon_w", "mon_h", "req_id",
        },
        _protocol.ExecuteDomAction: {"type", "dom_id", "action", "text", "press_enter", "req_id"},
        _protocol.ExecuteMediaAction: {"type", "media_action", "req_id"},
        _protocol.ScrollDom: {
            "type", "gaze_x", "gaze_y", "direction", "amount", "continuous", "req_id",
        },
        _protocol.GetActiveTab: {"type", "req_id"},
        _protocol.ListTabs: {"type", "req_id"},
        _protocol.SwitchTabDirection: {"type", "direction", "req_id"},
        _protocol.SwitchTabId: {"type", "tab_id", "req_id"},
        _protocol.NewTab: {"type", "url", "req_id"},
    }
    wire_types = set()
    for sample in samples:
        req_id = None if isinstance(sample, (_protocol.GazeUpdate, _protocol.PointerAnchor)) else "r"
        wire = _protocol.encode_command(sample, req_id)
        wire_types.add(wire["type"])
        assert set(wire) == expected_keys[type(sample)]
        assert _protocol.decode_command(wire) == sample
    assert wire_types == {
        "gaze_update",
        "pointer_anchor",
        "get_dom_candidates",
        "execute_dom_action",
        "execute_media_action",
        "scroll_dom",
        "get_active_tab",
        "list_tabs",
        "switch_tab",
        "new_tab",
    }


def test_bridge_parses_extension_responses_and_selects_tab_commands() -> None:
    from keyless.browser.bridge import FirefoxDOMBridge

    bridge = FirefoxDOMBridge()
    try:
        bridge._request_sync = lambda command, timeout: _protocol.CommandResponse(  # type: ignore[method-assign]
            "r", True, {"id": 7, "windowId": 1, "index": 0, "title": "YouTube", "url": "https://y"}
        )
        tab = bridge.get_active_tab()
        assert tab is not None and (tab.tab_id, tab.title, tab.active) == (7, "YouTube", True)

        tabs = {
            "tabs": [
                {"id": 1, "windowId": 1, "index": 0, "active": True, "title": "YouTube", "url": "u1"},
                {"id": 2, "windowId": 1, "index": 1, "active": False, "title": "Gemini", "url": "u2"},
            ]
        }
        commands: list[Any] = []

        def respond(command: Any, timeout: float) -> Any:
            commands.append(command)
            if isinstance(command, _protocol.ListTabs):
                return _protocol.CommandResponse("r", True, tabs)
            if isinstance(command, _protocol.SwitchTabId):
                return _protocol.CommandResponse("r", True, {})
            return _protocol.CommandResponse("r", False)

        bridge._request_sync = respond  # type: ignore[method-assign]
        assert [t.tab_id for t in bridge.list_tabs()] == [1, 2]
        assert bridge.switch_tab("gemini") == "Gemini"
        assert commands[-1] == _protocol.SwitchTabId(2)

        bridge._request_sync = lambda command, timeout: _protocol.CommandResponse(  # type: ignore[method-assign]
            "r",
            True,
            {
                "candidates": [
                    {
                        "dom_id": 3,
                        "tag": "button",
                        "role": "button",
                        "primary_label": "Play",
                        "visible_text": "Play",
                        "aria_label": "",
                        "icon_hints": "",
                        "aliases": ["play"],
                        "gaze_dist_px": 12.5,
                        "screen_x": 100,
                        "screen_y": 200,
                    }
                ]
            },
        )
        candidates = bridge.get_dom_candidates(300.0, 400.0)
        assert candidates[0].dom_id == 3 and candidates[0].is_editable is False

        bridge._request_sync = lambda command, timeout: _protocol.CommandResponse("r", False)  # type: ignore[method-assign]
        assert bridge.get_active_tab() is None
        assert bridge.list_tabs() == []
        assert bridge.get_dom_candidates(1.0, 2.0) == []
    finally:
        bridge._loop.close()


def test_agent_max_steps_and_barge_in_cancellation() -> None:
    session = _FakeSession()

    async def _navigate(_system: str, _user: str, _img: bytes | None) -> AgentAction:
        return AgentAction(thought="keep going", tool="navigate", url="https://example.com")

    agent = VoiceBrowserAgent(session, planner=_navigate, max_steps=2)  # type: ignore[arg-type]
    assert asyncio.run(agent.run_goal("browse around")) == (
        "Reached the maximum number of browser steps."
    )
    assert session.actions == [("navigate", "https://example.com")] * 2

    cancelling = VoiceBrowserAgent(session, planner=_navigate)  # type: ignore[arg-type]

    async def _cancel_after_plan(_system: str, _user: str, _img: bytes | None) -> AgentAction:
        cancelling.cancel()
        return AgentAction(thought="never runs", tool="navigate", url="https://example.com")

    cancelling.planner = _cancel_after_plan
    assert asyncio.run(cancelling.run_goal("open something")) == "Cancelled."
    assert session.actions == [("navigate", "https://example.com")] * 2
