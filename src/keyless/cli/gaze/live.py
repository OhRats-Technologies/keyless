"""`keyless gaze run|record|replay`: publish, capture and replay sessions."""

from __future__ import annotations

import time
from pathlib import Path

import typer
from rich.table import Table

from keyless.cli.output import console
from keyless.config import AppConfig

METRIC_ROWS = (
    ("candidate_recall@3", "candidate_recall@3"),
    ("top1", "top1"),
    ("top3", "top3"),
    ("hit@25", "hit@25"),
    ("hit@50", "hit@50"),
    ("hit@100", "hit@100"),
    ("misclicks_per_hour", "misclicks/h"),
    ("abstention", "abstention"),
    ("actions_per_correction", "actions/correction"),
    ("baseline_top1", "baseline_top1"),
)


def gaze_run(
    mode: str = typer.Option(
        "auto",
        "--mode",
        help="Camera mode: auto | mono (monocular 1-cam) | stereo (binocular 2-cam).",
    ),
    camera: str | None = typer.Option(
        None,
        "--camera",
        help="Optional single camera path or index override.",
    ),
    duration: float = typer.Option(
        0.0,
        "--duration",
        min=0.0,
        help="Stop automatically after N seconds (0 runs until Ctrl+C).",
    ),
    min_clicks: int = typer.Option(
        5,
        "--min-clicks",
        min=2,
        help="Natural clicks required before blending from cold-start prior to ridge adaptation.",
    ),
    ridge_alpha: float = typer.Option(
        0.01,
        "--ridge-alpha",
        min=1e-6,
        help="L2 regularization strength for online ridge adaptation.",
    ),
    adapt_clicks: bool = typer.Option(
        True,
        "--clicks/--no-clicks",
        help="Passively adapt from natural physical clicks (zero dot grid, reversible).",
    ),
) -> None:
    """Publish live monocular webcam gaze frames to the shared-memory seam."""
    from keyless.gaze.monocular import MonocularGazePublisher

    cfg = AppConfig.load()
    pub = MonocularGazePublisher(
        cfg,
        camera_id=camera,
        camera_mode=mode,
        min_clicks=min_clicks,
        ridge_alpha=ridge_alpha,
        enable_click_adaptation=adapt_clicks,
    )
    console.print(
        f"[green]Starting monocular gaze publisher[/green] "
        f"(display {pub.layout.total_width}x{pub.layout.total_height}, "
        f"shm={pub.shm_name}, passive_clicks={adapt_clicks}). Press Ctrl+C to stop."
    )
    try:
        stats = pub.run(duration_sec=duration if duration > 0 else None)
    except Exception as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from exc

    console.print(
        f"Stopped monocular publisher: frames={stats['frames_read']}, "
        f"faces={stats['faces_detected']}, adapted_clicks={stats['clicks_adapted']}, "
        f"ridge_active={stats['using_ridge']}."
    )


def gaze_record(
    duration: float = typer.Option(
        0.0,
        "--duration",
        min=0.0,
        help="Stop automatically after N seconds (0 runs until Ctrl+C).",
    ),
    redact_text: bool = typer.Option(
        False,
        "--redact-text",
        help="Replace candidate text and transcripts with [redacted] in this session.",
    ),
    save_screenshots: bool = typer.Option(
        False,
        "--save-screenshots",
        help="Store content-addressed PNG screenshots in blobs/ for --regenerate eval.",
    ),
    ocr: bool = typer.Option(
        True,
        "--ocr/--no-ocr",
        help="Include OCR candidate generation when screenshots are captured.",
    ),
    with_camera: bool = typer.Option(
        True,
        "--camera/--no-camera",
        help="Attach live monocular webcam features and predicted gaze pixel to logged clicks.",
    ),
    session_id: str | None = typer.Option(
        None,
        "--session-id",
        help="Optional explicit session id.",
    ),
) -> None:
    """Record live desktop clicks and screen candidates for Phase 1 recall eval."""
    from keyless.config.paths import current_paths
    from keyless.gaze.collect import SessionCollector
    from keyless.gaze.recorder import (
        LinuxClickObserver,
        SessionRecorder,
        build_live_generator,
        build_live_screen_provider,
    )
    from keyless.platform.router import current_host

    collector = SessionCollector(
        current_paths(),
        session_id=session_id,
        redact_text=redact_text,
    )
    mono_pub = None
    if with_camera:
        try:
            from keyless.gaze.monocular import MonocularGazePublisher

            mono_pub = MonocularGazePublisher(
                AppConfig.load(),
                enable_click_adaptation=False,
                publish_shm=True,
            )
            mono_pub.start()
            console.print("[green]Monocular webcam gaze stream attached.[/green]")
        except Exception as exc:
            console.print(
                f"[yellow]Monocular camera unavailable ({exc}); recording clicks and candidates only.[/yellow]"
            )
            mono_pub = None

    recorder = SessionRecorder(
        collector,
        build_live_generator(use_ocr=ocr),
        screen_provider=build_live_screen_provider(capture_pixels=(save_screenshots or ocr)),
        frame_provider=mono_pub.latest_frame_section if mono_pub is not None else None,
        save_screenshots=save_screenshots,
    )

    def _handle_click(x: float, y: float) -> None:
        gaze_px = mono_pub.latest_pixel() if mono_pub is not None else None
        recorder.record_click(x, y, gaze_pixel=gaze_px)
        if mono_pub is not None:
            mono_pub.on_click(x, y)

    observer = None
    if current_host() == "linux":
        observer = LinuxClickObserver(_handle_click)
        if not observer.start():
            console.print(
                f"[yellow]Live click observer unavailable: {observer.unavailable_reason}[/yellow]"
            )
            observer = None
    else:
        console.print(
            f"[yellow]Live global click hook is not yet wired on {current_host()}; "
            "waiting for duration/interrupt.[/yellow]"
        )

    console.print(f"[green]Recording session[/green] {recorder.session_id} -> {recorder.session_dir}")
    console.print("Press Ctrl+C to finish and flush.")
    started = time.monotonic()
    try:
        while True:
            if duration > 0 and (time.monotonic() - started) >= duration:
                break
            time.sleep(0.1)
    except KeyboardInterrupt:
        pass
    finally:
        if observer is not None:
            observer.stop()
        if mono_pub is not None:
            mono_pub.stop()
        recorder.close()

    stats = recorder.stats()
    console.print(
        f"Saved {stats['written']} event(s) ({stats['clicks']} click(s), "
        f"{stats['dropped_events']} dropped) -> {recorder.session_dir}"
    )


def gaze_replay(
    session_dir: Path = typer.Argument(
        ...,
        exists=True,
        file_okay=False,
        readable=True,
        help="Session directory written by keyless.gaze.collect.",
    ),
) -> None:
    """Replay one recorded session offline and print the decision metrics."""
    from keyless.gaze.metrics import metric_table
    from keyless.gaze.replay import SchemaError, load_session

    try:
        session = load_session(session_dir)
    except (SchemaError, FileNotFoundError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(1) from exc

    console.print(f"Session [bold]{session.session_id}[/bold] — {len(session.events)} events")
    values = metric_table(session.events)
    table = Table(title="Gaze v2 offline metrics", show_header=True)
    table.add_column("Metric", style="bold")
    table.add_column("Value", justify="right")
    for key, label in METRIC_ROWS:
        value = values.get(key)
        table.add_row(label, "n/a" if value is None else f"{value:.3f}")
    console.print(table)


def register(group: typer.Typer) -> None:
    group.command("run")(gaze_run)
    group.command("record")(gaze_record)
    group.command("replay")(gaze_replay)
