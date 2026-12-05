"""`keyless browser-sync`: clone Firefox stores into the Playwright profile."""

from __future__ import annotations

from pathlib import Path

import typer

from keyless.cli.output import console


def browser_sync(
    profile: Path | None = typer.Option(
        None,
        "--profile",
        help="Explicit source Firefox profile directory (auto-detects Snap/Flatpak/APT if omitted)",
    ),
    dest: Path | None = typer.Option(
        None,
        "--dest",
        help="Destination Playwright Firefox profile directory (default: keyless data dir)",
    ),
) -> None:
    """Clone cookies, storage, bookmarks, and saved logins from local Firefox into Keyless's Playwright Firefox."""
    from keyless.browser.profile_sync import sync_firefox_profile

    try:
        target, copied = sync_firefox_profile(src_profile=profile, dst_profile=dest)
    except FileNotFoundError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1) from exc

    console.print(f"[green]Synced Firefox stores into {target}[/green]")
    if copied:
        console.print(f"  Copied: {', '.join(copied)}")
    else:
        console.print("  [yellow]Source profile existed, but no cookie/storage files were found.[/yellow]")


def register(app: typer.Typer) -> None:
    app.command("browser-sync")(browser_sync)
