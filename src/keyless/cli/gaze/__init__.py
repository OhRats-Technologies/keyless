"""`keyless gaze`: the data flywheel commands."""

from __future__ import annotations

import typer

from . import evaluate, live, probe

gaze_app = typer.Typer(
    name="gaze",
    help="Gaze v2 data flywheel: collect, replay, and evaluate sessions.",
    no_args_is_help=True,
)


def register(app: typer.Typer) -> None:
    app.add_typer(gaze_app, name="gaze")
    live.register(gaze_app)
    probe.register(gaze_app)
    evaluate.register(gaze_app)
