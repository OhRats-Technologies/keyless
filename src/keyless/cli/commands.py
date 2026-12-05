"""`keyless commands`: list the built-in voice commands."""

from __future__ import annotations

import typer
from rich.table import Table

from keyless.cli.output import console


def commands_cmd(
    search: str = typer.Option("", "--search", "-s", help="Filter voice commands by keyword"),
) -> None:
    """List all built-in voice commands grouped by category."""
    from keyless.core.commands import filter_command_categories

    categories = filter_command_categories(search)
    if not categories:
        console.print(f"[yellow]No voice commands matching {search!r}.[/yellow]")
        return
    for cat in categories:
        table = Table(title=f"{cat.title} — {cat.summary}")
        table.add_column("Say", style="bold cyan", width=38)
        table.add_column("What it does")
        table.add_column("Examples", style="dim")
        for cmd in cat.commands:
            table.add_row(cmd.phrase, cmd.description, cmd.example)
        console.print(table)


def register(app: typer.Typer) -> None:
    app.command("commands")(commands_cmd)
