"""`keyless ui`: the loopback web UI with the optional macOS menu-bar item."""

from __future__ import annotations

import sys
import time

import typer

from keyless.cli.output import console


def ui(
    port: int = typer.Option(8766, help="Loopback port for the unified Keyless web UI"),
    host: str = typer.Option("127.0.0.1", help="Bind address (loopback only)"),
    no_open: bool = typer.Option(False, "--no-open", help="Start the server without launching a browser"),
    no_tray: bool = typer.Option(False, "--no-tray", help="macOS: do not show the menu-bar item"),
) -> None:
    """Start the local Keyless HTTP server and open the unified web UI in your browser."""
    from keyless.daemon import create_control_server
    from keyless.ipc.client import ControlClient
    from keyless.web import open_browser_url

    url = f"http://{host}:{port}"
    client = ControlClient(url, timeout=1.0)
    if client.ping():
        console.print(f"[green]Keyless is already running at {url}[/green]")
        if not no_open:
            open_browser_url(url)
        return

    server = create_control_server()
    bound = server.start(host=host, port=port)
    url = f"http://{host}:{bound}"
    console.print(f"[green]Keyless web UI listening at {url}[/green] (Ctrl+C to stop)")
    if not no_open:
        open_browser_url(url)
    if sys.platform == "darwin" and not no_tray:
        _run_macos_tray(server, url)
        return
    try:
        while True:
            time.sleep(3600.0)
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()


def _run_macos_tray(server, url: str) -> None:  # type: ignore[no-untyped-def]
    """Menu-bar item on the main thread; returns after Quit (or Ctrl+C) with the server stopped."""
    from keyless.platform.macos.tray import macOSTray
    from keyless.web import open_browser_url

    gaze = server.gaze_manager
    stopped = False

    def shutdown() -> None:
        nonlocal stopped
        if not stopped:
            stopped = True
            server.stop()  # stops gaze (pointer handed back, eye cursor closed) and the voice daemon

    def set_gaze(on: bool) -> None:
        if on:
            gaze.start_gaze(camera_mode="auto")
        else:
            gaze.stop_gaze()

    tray = macOSTray(
        open_ui=lambda: open_browser_url(url),
        gaze_running=lambda: bool(gaze.gaze_status().get("running")),
        set_gaze=set_gaze,
        on_quit=shutdown,
    )
    try:
        tray.run()
    finally:
        shutdown()


def register(app: typer.Typer) -> None:
    app.command("ui")(ui)
