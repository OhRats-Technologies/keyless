"""`keyless doctor`: one report of paths, hardware, permissions, and providers."""

from __future__ import annotations

import typer

from keyless.cli.output import console


def doctor(
    json_output: bool = typer.Option(False, "--json", help="Emit one JSON document for support/UI"),
    no_provider_check: bool = typer.Option(
        False, help="Skip provider network/process probes (keeps STT and capability checks)"
    ),
) -> None:
    """Report paths, cameras, audio, permissions, STT, providers, and capabilities."""
    from keyless.diagnostics.doctor import collect_doctor, format_text

    report = collect_doctor(check_providers=not no_provider_check)
    if json_output:
        typer.echo(report.to_json())
    else:
        console.print(format_text(report))


def register(app: typer.Typer) -> None:
    app.command("doctor")(doctor)
