"""`keyless update`: check for and install a newer release."""

from __future__ import annotations

import typer

from keyless.cli.output import console
from keyless.config import AppConfig


def update_cmd(
    check: bool = typer.Option(False, "--check", help="Only check for a newer release"),
    prerelease: bool = typer.Option(False, "--pre", help="Include prerelease builds"),
    yes: bool = typer.Option(False, "--yes", "-y", help="Apply an available update without prompting"),
) -> None:
    """Check for Keyless updates and install new releases (source, AppImage, or .deb)."""
    from keyless.updater import Updater

    cfg = AppConfig.load()
    channel = "prerelease" if prerelease else getattr(cfg, "update_channel", "stable")
    updater = Updater(channel=channel)  # type: ignore[arg-type]
    state = updater.check_for_updates(channel=channel)  # type: ignore[arg-type]
    if state.status == "failed":
        console.print(f"[red]{state.message}[/red]")
        raise typer.Exit(code=1)
    if state.status != "available" or not state.available_version:
        console.print(f"[green]{state.message}[/green] (install mode: {state.install_mode})")
        return

    console.print(
        f"[bold green]Keyless {state.available_version} is available[/bold green] "
        f"(current: {state.current_version}, mode: {state.install_mode})"
    )
    for note in state.release_notes[:5]:
        console.print(f"  • {note}")
    if check:
        return
    if not yes and not typer.confirm(f"Install Keyless {state.available_version} now?", default=True):
        return
    ok, msg = updater.apply_update()
    if not ok:
        console.print(f"[red]{msg}[/red]")
        raise typer.Exit(code=1)
    console.print(f"[green]{msg}[/green]")


def register(app: typer.Typer) -> None:
    app.command("update")(update_cmd)
