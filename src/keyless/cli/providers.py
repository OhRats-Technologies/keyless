"""`keyless providers`: bring-your-own AI provider commands."""

from __future__ import annotations

import typer
from rich.table import Table

from keyless.cli.output import console
from keyless.config import AppConfig

providers_app = typer.Typer(
    name="providers",
    help="Bring-your-own AI providers: OpenAI-compatible, Ollama, and ACP agents.",
    no_args_is_help=True,
)


@providers_app.command("presets")
def providers_presets() -> None:
    """List OpenAI-compatible endpoints and their key variables."""
    from keyless.models.providers.presets import load_presets

    table = Table(title="OpenAI-compatible presets")
    table.add_column("Id")
    table.add_column("Name")
    table.add_column("Base URL")
    table.add_column("Key")
    table.add_column("Local")
    for preset in load_presets():
        table.add_row(
            preset.id,
            preset.name,
            preset.base_url,
            preset.api_key_env or "none",
            "yes" if preset.local else "no",
        )
    console.print(table)


@providers_app.command("acp")
def providers_acp() -> None:
    """List ACP agents from the registry (or the offline fallback list)."""
    from keyless.models.providers.acp_registry import fetch_registry

    specs = fetch_registry()
    table = Table(title="ACP agents")
    table.add_column("Id")
    table.add_column("Name")
    table.add_column("Command")
    table.add_column("Source")
    table.add_column("Installed")
    for spec in specs:
        table.add_row(
            spec.id,
            spec.name,
            " ".join(spec.command) or "(no launch command)",
            spec.source,
            "yes" if spec.installed else "no",
        )
    console.print(table)


@providers_app.command("status")
def providers_status() -> None:
    """Show the configured text and gaze-VLM provider status."""
    from keyless.models.providers.roles import resolve_gaze_vlm_role, resolve_text_role

    cfg = AppConfig.load()
    for label, resolution in (
        ("text", resolve_text_role(cfg)),
        ("gaze VLM", resolve_gaze_vlm_role(cfg)),
    ):
        status = resolution.provider.status()
        console.print(
            f"[bold]{label}[/bold]: {resolution.provider.display_name} "
            f"({resolution.provider.model or 'model not set'}) -> [bold]{status.state.value}[/bold]"
        )
        if status.detail:
            console.print(f"  {status.detail}")
        for reason in resolution.reasons:
            console.print(f"  [yellow]{reason}[/yellow]")


@providers_app.command("set-key")
def providers_set_key(
    provider_id: str = typer.Argument(..., help="Preset id, e.g. openai or gemini"),
) -> None:
    """Store an API key in the OS keychain (never in settings.json)."""
    from keyless.models.providers.secrets import keyring_available, set_secret

    if not keyring_available():
        console.print("[red]The OS keychain is unavailable. Install the keyring backend.[/red]")
        raise typer.Exit(code=1)
    key = typer.prompt("API key", hide_input=True)
    set_secret(provider_id, key.strip())
    console.print(f"[green]Stored {provider_id} key in the OS keychain.[/green]")


@providers_app.command("delete-key")
def providers_delete_key(provider_id: str = typer.Argument(...)) -> None:
    """Remove an API key from the OS keychain."""
    from keyless.models.providers.secrets import delete_secret

    delete_secret(provider_id)
    console.print(f"Removed {provider_id} from the OS keychain (if present).")


def register(app: typer.Typer) -> None:
    app.add_typer(providers_app, name="providers")
