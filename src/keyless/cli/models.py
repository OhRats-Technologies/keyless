"""`keyless models`: download and verify pinned model assets and runtimes."""

from __future__ import annotations

import typer
from rich.table import Table

from keyless.cli.output import console

models_app = typer.Typer(
    name="models",
    help="Manage app-owned model assets (pinned, resumable, SHA-256 verified).",
    no_args_is_help=True,
)


def _model_asset(which: str):
    from keyless.models.catalog import get_asset, stt_assets, tts_assets

    if which in ("stt", "default"):
        assets = stt_assets()
        if not assets:
            raise typer.BadParameter("No STT assets are in the catalog.")
        return assets[0]
    if which in ("tts", "woof", "underdog"):
        assets = tts_assets()
        if not assets:
            raise typer.BadParameter("No TTS assets are in the catalog.")
        return assets[0]
    try:
        return get_asset(which)
    except KeyError as exc:
        raise typer.BadParameter(str(exc)) from exc


@models_app.command("status")
def models_status() -> None:
    """Show pinned assets, local state, and whether a receipt verifies."""
    from keyless.platform.cua import runtime as runtimes
    from keyless.models.catalog import ASSETS
    from keyless.models.store import ModelStore

    store = ModelStore()
    table = Table(title="App-owned models")
    table.add_column("Asset")
    table.add_column("State")
    table.add_column("Size")
    table.add_column("Path")
    for asset in ASSETS.values():
        status = store.status(asset, verify_hashes=False)
        table.add_row(
            asset.display_name,
            status.state.value,
            f"{asset.total_bytes / (1024 * 1024):.1f} MB",
            str(status.path),
        )
    console.print(table)

    runtime = runtimes.status()
    rtable = Table(title="Pinned runtimes")
    rtable.add_column("Runtime")
    rtable.add_column("State")
    rtable.add_column("Version")
    rtable.add_column("Path")
    rtable.add_row(
        f"cua-driver ({runtime.get('target')})",
        "ready" if runtime.get("ready") else "missing",
        str(runtime.get("version")),
        str(runtime.get("path")),
    )
    console.print(rtable)


@models_app.command("download")
def models_download(
    which: str = typer.Argument("stt", help="stt, cua-driver, or a pinned asset id"),
) -> None:
    """Download and verify a pinned model (or the pinned cua-driver runtime)."""
    if which == "cua-driver":
        from keyless.platform.cua import runtime as runtimes

        target = runtimes.current_target()
        console.print(
            f"Downloading [bold]cua-driver {runtimes.CUA_DRIVER_VERSION}[/bold] "
            f"({target.asset}, {target.bytes / (1024 * 1024):.1f} MB)..."
        )
        last = {"value": -10.0}

        def _progress(done: int, total: int) -> None:
            percent = (done / total * 100.0) if total else 0.0
            if percent - last["value"] >= 5.0 or percent >= 100.0:
                last["value"] = percent
                console.print(f"  {percent:5.1f}%  ({done / (1024 * 1024):.1f}/{total / (1024 * 1024):.1f} MB)")

        try:
            exe = runtimes.download(progress=_progress)
        except Exception as exc:
            console.print(f"[red]Download failed: {exc}[/red]")
            raise typer.Exit(code=1) from exc
        console.print(f"[green]Verified cua-driver at {exe}[/green] (receipt written).")
        return

    from keyless.models.downloader import download_asset

    asset = _model_asset(which)
    console.print(
        f"Downloading [bold]{asset.display_name}[/bold] "
        f"({asset.total_bytes / (1024 * 1024):.1f} MB, revision {asset.revision[:12]})..."
    )
    last_percent = {"value": -10.0}

    def _progress(update) -> None:
        if update.percent - last_percent["value"] >= 5.0 or update.percent >= 100.0:
            last_percent["value"] = update.percent
            console.print(
                f"  {update.percent:5.1f}%  {update.file_name} "
                f"({update.overall_done / (1024 * 1024):.1f}/"
                f"{update.overall_total / (1024 * 1024):.1f} MB)"
            )

    try:
        receipt = download_asset(asset, progress=_progress)
    except Exception as exc:
        console.print(f"[red]Download failed: {exc}[/red]")
        console.print("Partial files are kept; run the command again to resume.")
        raise typer.Exit(code=1) from exc
    console.print(
        f"[green]Verified and promoted {asset.id}[/green] "
        f"({len(receipt.files)} files, receipt written)."
    )


@models_app.command("verify")
def models_verify(which: str = typer.Argument("stt", help="stt or a pinned asset id")) -> None:
    """Re-hash every file and check the receipt."""
    from keyless.models.store import ModelStore

    asset = _model_asset(which)
    status = ModelStore().status(asset, verify_hashes=True)
    console.print(f"{asset.id}: [bold]{status.state.value}[/bold] — {status.detail}")
    if not status.ready:
        raise typer.Exit(code=1)


def register(app: typer.Typer) -> None:
    app.add_typer(models_app, name="models")
