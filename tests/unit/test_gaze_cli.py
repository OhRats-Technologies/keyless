"""CLI contract tests: entry point, command tree, flags, and `gaze replay` behavior."""

from __future__ import annotations

import importlib
import tomllib
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from keyless.cli import app

ROOT = Path(__file__).resolve().parents[2]

# Every command and option the CLI exposed before the `keyless/cli/` split.
# Positional arguments appear here as their param names.
EXPECTED_COMMANDS: dict[tuple[str, ...], set[str]] = {
    (): {"--help", "--install-completion", "--show-completion"},
    ("check-system",): {"--help"},
    ("test-cams",): {
        "--exp1",
        "--exp2",
        "--gain1",
        "--gain2",
        "--headless",
        "--help",
        "--no-headless",
        "--seconds",
    },
    ("run",): {
        "--acp-agent",
        "--action-backend",
        "--camera-backend",
        "--dictate-unprefixed",
        "--dry-run",
        "--exp1",
        "--exp2",
        "--eye-mouse",
        "--firefox-port",
        "--gain1",
        "--gain2",
        "--help",
        "--hotkey",
        "--llm-backend",
        "--llm-model",
        "--llm-preset",
        "--llm-provider",
        "--no-audio",
        "--no-dictate-unprefixed",
        "--no-dry-run",
        "--no-eye-mouse",
        "--no-firefox-bridge",
        "--no-no-audio",
        "--no-no-firefox-bridge",
        "--no-no-playwright-browser",
        "--no-no-vision",
        "--no-no-vlm",
        "--no-playwright-browser",
        "--no-pop-click",
        "--no-ptt",
        "--no-vision",
        "--no-vlm",
        "--no-vlm-remote-consent",
        "--pop-click",
        "--pop-peak",
        "--pop-rms",
        "--ptt",
        "--seconds",
        "--stt-provider",
        "--vlm-model",
        "--vlm-provider",
        "--vlm-remote-consent",
    },
    ("test-audio",): {"--help", "--min-peak", "--min-rms", "--no-transcribe", "--seconds", "--transcribe"},
    ("run-voice",): {
        "--acp-agent",
        "--dictate-unprefixed",
        "--dry-run",
        "--help",
        "--hotkey",
        "--llm-backend",
        "--llm-model",
        "--llm-preset",
        "--llm-provider",
        "--no-dictate-unprefixed",
        "--no-dry-run",
        "--pop-peak",
        "--pop-rms",
        "--seconds",
        "--stt-provider",
    },
    ("ui",): {"--help", "--host", "--no-open", "--no-tray", "--port"},
    ("serve",): {"--help", "--host", "--port"},
    ("doctor",): {"--help", "--json", "--no-no-provider-check", "--no-provider-check"},
    ("commands",): {"--help", "--search", "-s"},
    ("update",): {"--check", "--help", "--pre", "--yes", "-y"},
    ("browser-sync",): {"--dest", "--help", "--profile"},
    ("providers",): {"--help"},
    ("providers", "presets"): {"--help"},
    ("providers", "acp"): {"--help"},
    ("providers", "status"): {"--help"},
    ("providers", "set-key"): {"--help", "provider_id"},
    ("providers", "delete-key"): {"--help", "provider_id"},
    ("models",): {"--help"},
    ("models", "status"): {"--help"},
    ("models", "download"): {"--help", "which"},
    ("models", "verify"): {"--help", "which"},
    ("gaze",): {"--help"},
    ("gaze", "run"): {"--camera", "--clicks", "--duration", "--help", "--min-clicks", "--mode", "--no-clicks", "--ridge-alpha"},
    ("gaze", "record"): {
        "--camera",
        "--duration",
        "--help",
        "--no-camera",
        "--no-ocr",
        "--ocr",
        "--redact-text",
        "--save-screenshots",
        "--session-id",
    },
    ("gaze", "replay"): {"--help", "session_dir"},
    ("gaze", "probe"): {"--extractor", "--help", "--seed", "--test-fraction", "sessions_dir"},
    ("gaze", "eval-candidates"): {"--help", "--regenerate", "sessions_dir"},
}


def _walk(cmd, path: tuple[str, ...] = ()):
    yield path, cmd
    for name in getattr(cmd, "commands", {}) or {}:
        yield from _walk(cmd.commands[name], (*path, name))


def _flags(cmd) -> set[str]:
    flags: set[str] = {"--help"}
    for param in cmd.params:
        flags.update(getattr(param, "opts", []))
        flags.update(getattr(param, "secondary_opts", []))
    return flags


@pytest.fixture(scope="module")
def cli():
    return typer.main.get_command(app)


def test_command_tree_and_flags_are_preserved(cli) -> None:
    actual = {path: _flags(cmd) for path, cmd in _walk(cli)}
    assert actual == EXPECTED_COMMANDS


def test_every_command_help_exits_zero(cli) -> None:
    for path, _cmd in _walk(cli):
        result = CliRunner().invoke(app, [*path, "--help"])
        assert result.exit_code == 0, f"{path}: {result.output}"


def test_project_script_resolves_to_the_cli() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    entry = project["project"]["scripts"]["keyless"]
    module_name, _, attribute = entry.partition(":")
    assert callable(getattr(importlib.import_module(module_name), attribute))


def test_main_shim_shares_the_cli_app() -> None:
    from keyless.main import app as shim_app

    assert shim_app is app
