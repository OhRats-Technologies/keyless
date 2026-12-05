"""Concrete component builders used by the daemon composition root.

Each builder takes plain inputs and returns one component. The daemon session
never reaches into a subsystem itself: tests replace these callables with fakes
(see ``tests/unit/test_daemon_session.py``).
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from rich.console import Console

from keyless.browser.planner import ProviderEndpoint, build_browser_planner
from keyless.browser.runtime import BrowserRuntime
from keyless.config import AppConfig, current_paths, get_display_layout
from keyless.config.paths import AppPaths
from keyless.gaze import SharedMemoryGazeSource
from keyless.input.pointer import DryRunPointerBackend
from keyless.ipc.firefox_bridge import FirefoxDOMBridge
from keyless.platform.base import DisplayLayout, PointerBackend
from keyless.platform.router import create_pointer_backend, current_host

logger = logging.getLogger(__name__)


def desktop_bridge():  # type: ignore[no-untyped-def]
    """Accessibility bridge for the host, or an honest unsupported stub."""
    if current_host() == "macos":
        from keyless.platform.stub import UnsupportedAccessibilityBridge

        return UnsupportedAccessibilityBridge("macos")
    from keyless.platform.linux.accessibility import LinuxDesktopAccessibilityBridge

    return LinuxDesktopAccessibilityBridge()


def prune_retired_models() -> None:
    """Delete model directories for STT assets the app no longer ships."""
    from keyless.models.store import prune_legacy_stt_assets

    try:
        removed = prune_legacy_stt_assets()
    except OSError as exc:  # a read-only disk must not block startup
        logger.warning("retired model cleanup failed: %s", exc)
        return
    if removed:
        logger.info("removed retired model directories: %s", ", ".join(removed))


def create_control_server(paths: AppPaths | None = None):  # type: ignore[no-untyped-def]
    """Engine-owned control plane with the schema-v1 UI contract registered.

    Every host gets this factory instead of wiring the builder itself, so the
    contract is never forgotten. The ``ControlServer`` itself keeps the builder
    injectable so tests can exercise the 503 path.
    """
    from keyless.core.ui_contract import build_ui_state
    from keyless.ipc.control import ControlServer

    prune_retired_models()
    server = ControlServer(paths=paths)
    server.ui_contract_builder = build_ui_state
    return server


def create_browser_runtime(
    config: AppConfig,
    text_provider: object | None = None,
    vision_provider: object | None = None,
    speak: Callable[[str], object] | None = None,
) -> BrowserRuntime:
    """Build a BrowserRuntime wired to keyless's resolved text and vision providers."""
    resolved_text = (
        text_provider
        if text_provider is not None
        else ProviderEndpoint(
            kind="ollama",
            model=config.llm_model or config.ollama_model or "qwen2.5:14b",
            base_url="http://127.0.0.1:11434",
        )
    )
    resolved_vision = (
        vision_provider
        if vision_provider is not None
        else ProviderEndpoint(
            kind="ollama",
            model=config.gaze_vlm_model or "gemma4:e4b",
            base_url="http://127.0.0.1:11434",
        )
    )
    planner = build_browser_planner(
        text_provider=resolved_text,
        vision_provider=resolved_vision,
    )
    return BrowserRuntime(
        planner=planner,
        speak=speak,
        auto_seed_on_first_run=config.playwright_auto_seed_firefox,
    )


def make_gaze_source():  # type: ignore[no-untyped-def]
    """Attach to the shared-memory channel; raises FileNotFoundError when idle."""
    return SharedMemoryGazeSource()


def make_pointer(config: AppConfig, layout: DisplayLayout, dry_run: bool) -> PointerBackend:
    if dry_run:
        return DryRunPointerBackend(layout.total_width, layout.total_height)
    return create_pointer_backend(
        layout.total_width,
        layout.total_height,
        action_backend=config.action_backend,
    )


def make_gaze_sink(
    config: AppConfig, pointer: PointerBackend, dry_run: bool
) -> tuple[PointerBackend, object | None, bool]:
    from keyless.platform.cua.agent_cursor import create_gaze_sink

    return create_gaze_sink(config, pointer, dry_run)


def make_pointer_mode(overlay: object):  # type: ignore[no-untyped-def]
    if overlay is None or current_host() != "macos":
        return None
    from keyless.platform.macos.pointer_mode import MacOSPointerVisibility

    return MacOSPointerVisibility(overlay)


def make_firefox_bridge(config: AppConfig) -> FirefoxDOMBridge | None:
    if not config.firefox_bridge_enabled:
        return None
    return FirefoxDOMBridge(port=config.firefox_bridge_port)


class Recording:
    """Live schema-v0 session recording; never moves the real pointer."""

    def __init__(
        self,
        config: AppConfig,
        bridge: FirefoxDOMBridge | None,
        gaze_provider: Callable[[], tuple[float, float] | None],
        console: Console,
    ) -> None:
        from keyless.gaze.collect import SessionCollector
        from keyless.gaze.recorder import (
            LinuxClickObserver,
            SessionRecorder,
            build_live_generator,
            build_live_screen_provider,
        )

        self.console = console
        self.recorder = SessionRecorder(
            SessionCollector(current_paths(), redact_text=config.gaze_collect_redact_text),
            build_live_generator(dom_bridge=bridge, use_ocr=False),
            screen_provider=build_live_screen_provider(capture_pixels=False),
        )
        self._observer: LinuxClickObserver | None = None
        if current_host() == "linux":
            self._observer = LinuxClickObserver(
                lambda x, y: self.recorder.record_click(x, y, gaze_pixel=gaze_provider())
            )

    def start(self) -> None:
        self.console.print(
            f"[cyan]Gaze v2 session recording enabled -> {self.recorder.session_dir}[/cyan]"
        )
        if self._observer is None:
            return
        if not self._observer.start():
            self.console.print(
                f"[yellow]Click observer unavailable ({self._observer.unavailable_reason}); "
                "recording voice/gaze events only.[/yellow]"
            )
            self._observer = None

    def stop(self) -> None:
        if self._observer is not None:
            self._observer.stop()
        self.recorder.close()


def make_recording(
    config: AppConfig,
    bridge: FirefoxDOMBridge | None,
    gaze_provider: Callable[[], tuple[float, float] | None],
    console: Console,
) -> Recording | None:
    if not config.gaze_collect_enabled:
        return None
    return Recording(config, bridge, gaze_provider, console)


def default_layout() -> DisplayLayout:
    return get_display_layout()
