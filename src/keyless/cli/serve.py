"""`keyless serve`: the loopback HTTP control plane."""

from __future__ import annotations

import time

import typer

from keyless.cli.output import console


def serve(
    port: int = typer.Option(8766, help="Loopback port for the Keyless HTTP control plane and web UI"),
    host: str = typer.Option("127.0.0.1", help="Bind address (loopback only)"),
) -> None:
    """Run the loopback HTTP control plane and unified web UI server."""
    from keyless.daemon import create_control_server

    from keyless.config import AppConfig
    from keyless.daemon.components import make_firefox_bridge

    cfg = AppConfig.load()
    bridge = make_firefox_bridge(cfg) if cfg.firefox_bridge_enabled else None
    if bridge is not None:
        bridge.start()
        console.print(
            f"[green]Browser bridge listening on ws://127.0.0.1:{bridge.bound_port}[/green]"
        )

    server = create_control_server()
    bound = server.start(host=host, port=port)
    console.print(
        f"[green]Keyless control plane on http://127.0.0.1:{bound}[/green] "
        "(GET /v1/status, /v1/doctor, /v1/history; POST /v1/start, /v1/pause)"
    )
    try:
        while True:
            time.sleep(3600.0)
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
        if bridge is not None:
            bridge.stop()


def register(app: typer.Typer) -> None:
    app.command("serve")(serve)
