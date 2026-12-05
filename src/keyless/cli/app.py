"""Assemble the `keyless` Typer application from the command modules."""

from __future__ import annotations

import typer

from keyless.cli import (
    audio,
    browser,
    commands,
    doctor,
    gaze,
    hardware,
    models,
    providers,
    run,
    run_voice,
    serve,
    ui,
    update,
)

app = typer.Typer(
    name="keyless",
    help="Dual-camera stereo gaze tracking, pop-click detection, and voice/AI control.",
    no_args_is_help=True,
)

hardware.register(app)
run.register(app)
audio.register(app)
run_voice.register(app)
ui.register(app)
serve.register(app)
doctor.register(app)
commands.register(app)
update.register(app)
browser.register(app)
providers.register(app)
models.register(app)
gaze.register(app)
