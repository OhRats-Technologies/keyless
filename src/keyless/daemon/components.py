"""Concrete component builders used by the daemon composition root.

Each builder takes plain inputs and returns one component. The daemon session
never reaches into a subsystem itself: tests replace these callables with fakes
(see ``tests/unit/test_daemon_session.py``).
"""

from __future__ import annotations

import sys

import logging
import threading
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from rich.console import Console

from keyless.browser.bridge_protocol import AgentStatus
from keyless.browser.bridge_surface import BridgeSurface
from keyless.browser.planner import ProviderEndpoint, build_browser_planner
from keyless.browser.runtime import BrowserRuntime
from keyless.config import AppConfig, current_paths
from keyless.config.paths import AppPaths
from keyless.gaze import SharedMemoryGazeSource
from keyless.input.pointer import DryRunPointerBackend
from keyless.browser.bridge import BrowserBridge
from keyless.platform.base import DisplayLayout, PointerBackend
from keyless.platform.router import create_pointer_backend, current_host, get_display_layout

if TYPE_CHECKING:
    from keyless.ipc.model_jobs import ModelJobService

logger = logging.getLogger(__name__)


def desktop_bridge():  # type: ignore[no-untyped-def]
    """Accessibility bridge for the host, or an honest unsupported stub."""
    host = current_host()
    if host == "macos":
        from keyless.platform.macos.accessibility import MacOSDesktopAccessibilityBridge

        return MacOSDesktopAccessibilityBridge()
    if host == "linux":
        from keyless.platform.linux.accessibility import LinuxDesktopAccessibilityBridge

        return LinuxDesktopAccessibilityBridge()
    from keyless.platform.stub import UnsupportedAccessibilityBridge

    return UnsupportedAccessibilityBridge(host)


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
    """Engine-owned control plane with every upward dependency injected.

    Every host gets this factory instead of wiring the builder itself, so the
    contract is never forgotten. The ``ControlServer`` keeps the UI builder
    injectable so tests can exercise the 503 path.
    """
    from keyless.core.ui_contract import build_ui_state
    from keyless.diagnostics.doctor import collect_doctor
    from keyless.ipc.control import ControlServer
    from keyless.web import STATIC_DIR
    from keyless.web.runtime import WebGazeManager, manual_input_command

    prune_retired_models()
    resolved = paths or current_paths()
    server = ControlServer(
        paths=resolved,
        gaze_manager=WebGazeManager(resolved),
        model_service=_model_job_service(resolved),
        doctor=lambda: collect_doctor(paths=resolved, check_providers=False).as_dict(),
        static_dir=STATIC_DIR,
        manual_input_command=manual_input_command,
    )
    server.ui_contract_builder = build_ui_state
    return server


def _model_job_service(paths: AppPaths) -> ModelJobService:
    """Adapt the models package to the control plane's download-job protocol."""
    from keyless.ipc.model_jobs import DownloadView, ModelAssetView, ModelJobService
    from keyless.models.catalog import DEFAULT_STT_ASSET_ID, get_asset
    from keyless.models.downloader import DownloadCancelled, DownloadProgress, download_asset
    from keyless.models.store import ModelStore

    def asset() -> ModelAssetView:
        item = get_asset(DEFAULT_STT_ASSET_ID)
        status = ModelStore(paths).status(item)
        return ModelAssetView(
            id=item.id,
            name=item.display_name,
            size=item.total_bytes,
            state=status.state.value,
            ready=status.ready,
            selected=AppConfig.load(paths.settings_path).stt_model_id,
        )

    def download(progress: Callable[[DownloadView], None], cancel: threading.Event) -> None:
        item = get_asset(DEFAULT_STT_ASSET_ID)

        def on_progress(update: DownloadProgress) -> None:
            progress(
                DownloadView(
                    percent=update.percent,
                    bytes_done=update.overall_done,
                    bytes_total=update.overall_total,
                    file_name=update.file_name,
                    file_index=update.file_index,
                    file_count=update.file_count,
                )
            )

        try:
            download_asset(item, paths=paths, store=ModelStore(paths), progress=on_progress, cancel=cancel)
        except DownloadCancelled:
            return

    return ModelJobService(asset=asset, download=download)


def create_browser_runtime(
    config: AppConfig,
    text_provider: object | None = None,
    vision_provider: object | None = None,
    speak: Callable[[str], object] | None = None,
    bridge: BrowserBridge | None = None,
    assistant_path: Path | None = None,
) -> BrowserRuntime | None:
    """Build a BrowserRuntime wired to keyless's resolved text and vision providers.

    The WebExtension DOM bridge is the only browser surface: it drives the
    user's own Chrome. With no bridge there is no browser runtime. Stop from
    the in-page panel cancels the active goal.
    """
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
    planner_text = resolved_text
    if config.browser_planner_preset:
        from keyless.config.presets import get_preset
        from keyless.models.providers.secrets import resolve_api_key

        preset = get_preset(config.browser_planner_preset)
        planner_text = ProviderEndpoint(
            kind="openai_compat",
            model=preset.default_model,
            base_url=preset.base_url,
            api_key=resolve_api_key(preset.id, preset.api_key_env) or "",
        )
    planner = build_browser_planner(
        text_provider=planner_text,
        vision_provider=resolved_vision,
    )
    if bridge is None:
        return None

    def push_status(state: str, goal: str, steps: list[dict[str, Any]]) -> None:
        bridge.push_agent_status(AgentStatus(state=state, goal=goal, steps=steps))  # type: ignore[arg-type]
        if assistant_path is not None:
            _publish_agent_to_hud(assistant_path, state, goal, steps)

    native_click = None
    if sys.platform == "darwin":
        from keyless.platform.macos.native_click import click_at

        native_click = click_at
    runtime = BrowserRuntime(
        planner=planner, speak=speak,
        session=BridgeSurface(bridge, native_click=native_click), on_status=push_status,
    )
    bridge.on_agent_stop = runtime.cancel
    return runtime


_HUD_PHASE = {"running": "acting", "done": "responding", "failed": "error", "stopped": "responding"}


def _publish_agent_to_hud(
    path: Path, state: str, goal: str, steps: list[dict[str, Any]]
) -> None:
    """Show the browser agent in the desktop HUD, the one computer-wide overlay."""
    from keyless.ipc.transcript import write_assistant_state

    phase = _HUD_PHASE.get(state)
    if phase is None:
        return
    last = steps[-1] if steps else {}
    step_line = " ".join(part for part in (last.get("label"), last.get("detail")) if part)
    done = state != "running"
    write_assistant_state(
        path,
        phase=phase,
        transcript=goal,
        reasoning=("Browser agent" if done else f"Browser agent - step {max(1, len(steps))}"),
        response=("Stopped." if state == "stopped" else step_line or "Starting"),
        action="" if done else "browser",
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


def make_firefox_bridge(config: AppConfig) -> BrowserBridge | None:
    if not config.firefox_bridge_enabled:
        return None
    return BrowserBridge(port=config.firefox_bridge_port)


class Recording:
    """Live schema-v0 session recording; never moves the real pointer."""

    def __init__(
        self,
        config: AppConfig,
        bridge: BrowserBridge | None,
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
    bridge: BrowserBridge | None,
    gaze_provider: Callable[[], tuple[float, float] | None],
    console: Console,
) -> Recording | None:
    if not config.gaze_collect_enabled:
        return None
    return Recording(config, bridge, gaze_provider, console)


def default_layout() -> DisplayLayout:
    return get_display_layout()
