"""`keyless test-audio`: live mic, pop detector and optional STT check."""

from __future__ import annotations

import time

import typer

from keyless.cli.output import console
from keyless.config import AppConfig


def test_audio(
    seconds: float = typer.Option(5.0, help="Seconds to monitor live mic for pops & plosive rejection"),
    min_peak: float | None = typer.Option(None, help="Minimum high-pass peak threshold (default 0.25)"),
    min_rms: float | None = typer.Option(None, help="Minimum chunk RMS threshold (default 0.032)"),
    transcribe: bool = typer.Option(False, help="Also test STT transcription on captured audio"),
) -> None:
    """Test the mic stream, plosive-gated lip-pop detector, and optional STT."""
    import numpy as np

    from keyless.audio.pop_detector import PopEvalResult, PopTriggerStateMachine
    from keyless.audio.stt_engine import UnifiedAudioService
    from keyless.voice.stt.factory import create_stt_engine

    cfg = AppConfig.load()
    pop = PopTriggerStateMachine(
        min_peak=min_peak if min_peak is not None else cfg.pop_min_peak,
        min_rms=min_rms if min_rms is not None else cfg.pop_min_rms,
    )
    recorded: list[np.ndarray] = []
    max_stats = {"peak": 0.0, "rms": 0.0}

    def _on_pop() -> None:
        console.print("[bold green]POP! -> click triggered[/bold green]")

    def _on_eval(res: PopEvalResult) -> None:
        if res.peak > max_stats["peak"]:
            max_stats["peak"] = res.peak
        if res.rms > max_stats["rms"]:
            max_stats["rms"] = res.rms
        if res.rejected_plosive:
            console.print(f"[yellow]Rejected plosive/speech[/yellow] (rms={res.rms:.3f})")

    svc = UnifiedAudioService(
        pop_detector=pop,
        on_pop=_on_pop,
        on_eval=_on_eval,
        device=cfg.audio_device,
    )
    if transcribe:
        svc.begin_ptt()
        svc.pop_detector.set_muted(False)

    console.print(
        f"Listening on mic for {seconds:.1f}s (min_peak={pop.min_peak:.2f}, min_rms={pop.min_rms:.3f})..."
    )
    svc.start()
    try:
        t0 = time.monotonic()
        while (time.monotonic() - t0) < seconds:
            time.sleep(0.05)
    except KeyboardInterrupt:
        pass
    finally:
        if transcribe:
            recorded = list(svc._ptt_chunks)
        svc.stop()

    console.print(
        f"Pop triggers: [green]{pop.total_triggers}[/green] | "
        f"Rejected plosives: [yellow]{pop.total_rejected_plosives}[/yellow] | "
        f"Max peak={max_stats['peak']:.3f}, Max rms={max_stats['rms']:.3f}, Floor={pop._noise_floor:.4f}"
    )
    if transcribe and recorded:
        try:
            stt = create_stt_engine(cfg).engine
        except Exception as exc:
            console.print(f"[red]{exc}[/red]")
            raise typer.Exit(code=1) from exc
        started = time.perf_counter()
        text = stt.transcribe(np.concatenate(recorded))
        dt_ms = (time.perf_counter() - started) * 1000.0
        info = stt.status()
        console.print(
            f"STT {info.name} ({info.device}/{info.compute_type}, {dt_ms:.0f}ms): "
            f"[cyan]{text!r}[/cyan]"
        )
        stt.close()


def register(app: typer.Typer) -> None:
    app.command("test-audio")(test_audio)
