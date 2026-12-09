"""`keyless run`: the combined gaze-overlay and voice daemon."""

from __future__ import annotations

import typer

from keyless.cli.output import console
from keyless.cli.runtime import apply_runtime_overrides
from keyless.config import AppConfig


def run_all(
    exp1: int | None = typer.Option(None, help="Cam1 manual exposure"),
    gain1: int | None = typer.Option(None, help="Cam1 sensor gain"),
    exp2: int | None = typer.Option(None, help="Cam2 manual exposure"),
    gain2: int | None = typer.Option(None, help="Cam2 sensor gain"),
    hotkey: str | None = typer.Option(None, help="Evdev PTT hotkey (default KEY_RIGHTCTRL)"),
    stt_provider: str | None = typer.Option(None, help="STT compute: auto | cpu | cuda (auto = CUDA when available)"),
    llm_backend: str | None = typer.Option(None, help="LLM backend: auto | ollama | gemini | acp"),
    llm_provider: str | None = typer.Option(None, help="Provider: auto | ollama | gemini | openai_compat | acp"),
    llm_preset: str | None = typer.Option(None, help="OpenAI-compatible preset (openai, openrouter, groq, ...)"),
    llm_model: str | None = typer.Option(None, help="Text model name for the selected provider"),
    acp_agent: str | None = typer.Option(None, help="ACP agent id (default opencode)"),
    vlm_model: str | None = typer.Option(None, help="Vision grounding model (default gemma4:e4b)"),
    vlm_provider: str | None = typer.Option(None, help="Gaze VLM provider: auto | ollama | openai_compat"),
    vlm_remote_consent: bool = typer.Option(
        False, help="Allow screenshots to leave this device for the gaze VLM"
    ),
    no_vlm: bool = typer.Option(False, help="Disable gaze-foveated OCR/VLM voice clicking"),
    ptt: bool = typer.Option(False, help="Use Push-to-Talk hotkey instead of always-on VAD"),
    pop_click: bool | None = typer.Option(
        None,
        "--pop-click/--no-pop-click",
        help="Enable/disable 75ms speech-vetoed acoustic pop click",
    ),
    eye_mouse: bool | None = typer.Option(
        None,
        "--eye-mouse/--no-eye-mouse",
        help="Let gaze drive OS cursor (default: internal gaze guide only)",
    ),
    camera_backend: str | None = typer.Option(
        None,
        help="Camera capture backend: v4l2 | pipewire (mono sharing)",
    ),
    action_backend: str | None = typer.Option(
        None,
        help="Discrete input actions: native | cua (pinned cua-driver binary)",
    ),
    firefox_port: int | None = typer.Option(None, help="Browser DOM WebSocket bridge port (default 8765)"),
    no_firefox_bridge: bool = typer.Option(False, help="Disable Tier-0 browser WebSocket DOM bridge"),
    pop_peak: float | None = typer.Option(None, help="Pop detector peak threshold"),
    pop_rms: float | None = typer.Option(None, help="Pop detector RMS threshold"),
    dictate_unprefixed: bool = typer.Option(False, help="Type unprefixed speech directly"),
    silent: bool | None = typer.Option(
        None,
        "--silent/--no-silent",
        help="Public silent mode (Long blink=Yes, Head L=Next, Head R=Navigate, Head U/D=Scroll; mic & TTS off)",
    ),
    no_vision: bool = typer.Option(False, help="Disable dual-camera gaze tracking"),
    no_audio: bool = typer.Option(False, help="Disable pop-click & voice STT"),
    dry_run: bool = typer.Option(False, help="Run without emitting /dev/uinput events"),
    seconds: float | None = typer.Option(None, help="Optional run duration in seconds"),
) -> None:
    """Run the combined gaze-overlay + always-on VAD/VLM voice daemon."""
    from keyless.daemon import run_combined_daemon

    cfg = apply_runtime_overrides(
        AppConfig.load(),
        camera_backend=camera_backend,
        action_backend=action_backend,
        exp1=exp1,
        gain1=gain1,
        exp2=exp2,
        gain2=gain2,
        hotkey=hotkey,
        stt_provider=stt_provider,
        llm_backend=llm_backend,
        llm_provider=llm_provider,
        llm_preset=llm_preset,
        llm_model=llm_model,
        acp_agent=acp_agent,
        vlm_model=vlm_model,
        vlm_provider=vlm_provider,
        vlm_remote_consent=vlm_remote_consent,
        no_vlm=no_vlm,
        ptt=ptt,
        pop_click=pop_click,
        eye_mouse=eye_mouse,
        firefox_port=firefox_port,
        no_firefox_bridge=no_firefox_bridge,
        pop_peak=pop_peak,
        pop_rms=pop_rms,
        silent=silent,
    )
    run_combined_daemon(
        config=cfg,
        enable_vision=not no_vision,
        enable_audio=(not no_audio) and (not cfg.silent_blink_mode),
        dictate_unprefixed=dictate_unprefixed,
        dry_run=dry_run,
        duration_sec=seconds,
        console=console,
        silent_mode=cfg.silent_blink_mode,
    )


def register(app: typer.Typer) -> None:
    app.command("run")(run_all)
