"""`keyless run-voice`: the pop-click and PTT voice router without gaze."""

from __future__ import annotations

import typer

from keyless.cli.output import console
from keyless.cli.runtime import apply_runtime_overrides
from keyless.config import AppConfig


def run_voice(
    hotkey: str | None = typer.Option(None, help="Evdev PTT hotkey (default KEY_RIGHTCTRL)"),
    stt_provider: str | None = typer.Option(None, help="STT compute: auto | cpu | cuda (auto = CUDA when available)"),
    llm_backend: str | None = typer.Option(None, help="LLM backend: auto | ollama | gemini | acp"),
    llm_provider: str | None = typer.Option(None, help="Provider: auto | ollama | gemini | openai_compat | acp"),
    llm_preset: str | None = typer.Option(None, help="OpenAI-compatible preset (openai, openrouter, groq, ...)"),
    llm_model: str | None = typer.Option(None, help="Text model name for the selected provider"),
    acp_agent: str | None = typer.Option(None, help="ACP agent id (default opencode)"),
    pop_peak: float | None = typer.Option(None, help="Pop detector peak threshold (default 0.25)"),
    pop_rms: float | None = typer.Option(None, help="Pop detector RMS threshold (default 0.032)"),
    dictate_unprefixed: bool = typer.Option(False, help="Type unprefixed speech directly"),
    dry_run: bool = typer.Option(False, help="Log actions without emitting /dev/uinput events"),
    seconds: float | None = typer.Option(None, help="Optional run duration in seconds"),
) -> None:
    """Run only the pop-click + evdev PTT voice router."""
    from keyless.daemon import run_combined_daemon

    cfg = apply_runtime_overrides(
        AppConfig.load(),
        hotkey=hotkey,
        stt_provider=stt_provider,
        llm_backend=llm_backend,
        llm_provider=llm_provider,
        llm_preset=llm_preset,
        llm_model=llm_model,
        acp_agent=acp_agent,
        pop_peak=pop_peak,
        pop_rms=pop_rms,
    )
    run_combined_daemon(
        config=cfg,
        enable_vision=False,
        enable_audio=True,
        dictate_unprefixed=dictate_unprefixed,
        dry_run=dry_run,
        duration_sec=seconds,
        console=console,
    )


def register(app: typer.Typer) -> None:
    app.command("run-voice")(run_voice)
