"""CLI contract tests: entry point, command tree, flags, and `gaze replay` behavior."""

from __future__ import annotations

import dataclasses
import importlib
import json
import tomllib
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from keyless.cli import app
from keyless.cli.runtime import apply_runtime_overrides
from keyless.config import AppConfig
from keyless.config.paths import HOME_ENV, AppPaths, default_paths
from keyless.gaze.collect import SessionCollector
from keyless.gaze.schema import make_event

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


def test_runtime_overrides_leave_config_untouched_when_unset() -> None:
    cfg = AppConfig()
    before = dataclasses.replace(cfg)
    assert apply_runtime_overrides(cfg) == before


@pytest.mark.parametrize(
    ("kwargs", "field", "expected"),
    [
        ({"exp1": 111}, "cam1_exposure", 111),
        ({"gain1": 99}, "cam1_gain", 99),
        ({"hotkey": "KEY_F13"}, "ptt_hotkey", "KEY_F13"),
        ({"llm_provider": "gemini"}, "llm_provider", "gemini"),
        ({"acp_agent": "claude"}, "acp_agent_id", "claude"),
        ({"vlm_model": "qwen"}, "gaze_vlm_model", "qwen"),
        ({"pop_click": True}, "enable_pop_click", True),
        ({"eye_mouse": True}, "gaze_cursor_control", True),
        ({"firefox_port": 9000}, "firefox_bridge_port", 9000),
        ({"camera_backend": "pipewire"}, "camera_backend", "pipewire"),
        ({"action_backend": "cua"}, "action_backend", "cua"),
        ({"no_vlm": True}, "gaze_vlm_enabled", False),
        ({"ptt": True}, "always_on_voice", False),
        ({"no_firefox_bridge": True}, "firefox_bridge_enabled", False),
        ({"no_playwright_browser": True}, "playwright_browser_enabled", False),
    ],
)
def test_runtime_overrides_apply_each_option(kwargs, field, expected) -> None:
    cfg = apply_runtime_overrides(AppConfig(), **kwargs)
    assert getattr(cfg, field) == expected


def test_runtime_overrides_ignore_unknown_backends() -> None:
    original = AppConfig()
    cfg = apply_runtime_overrides(
        AppConfig(), camera_backend="bogus", action_backend="bogus"
    )
    assert cfg.camera_backend == original.camera_backend
    assert cfg.action_backend == original.action_backend


@pytest.fixture
def paths(tmp_path) -> AppPaths:
    resolved = default_paths(env={HOME_ENV: str(tmp_path)}, platform_name="linux")
    resolved.ensure_directories()
    return resolved


@pytest.fixture
def session_dir(paths: AppPaths):
    collector = SessionCollector(paths, session_id="cli-session")
    collector.record(
        make_event(
            "cli-session",
            1_000_000_000,
            screen={
                "display_id": 1,
                "app": "Chrome",
                "window_id": 7,
                "screenshot": "a" * 64,
                "candidates": [
                    {"id": "c1", "bbox": [0.0, 0.0, 20.0, 20.0], "role": "button", "score": 0.9},
                    {"id": "c2", "bbox": [30.0, 0.0, 20.0, 20.0], "role": "button", "score": 0.2},
                ],
            },
            prediction={"top": "c1", "p": 0.9, "entropy": 0.3, "pixel": [10.0, 10.0]},
            interaction={
                "kind": "click",
                "mouse": [11.0, 10.0],
                "target": "c1",
                "accepted": True,
                "latency_ms": 90,
            },
        )
    )
    collector.record(
        make_event(
            "cli-session",
            2_000_000_000,
            interaction={"kind": "click", "mouse": [40.0, 40.0], "target": None, "accepted": False},
        )
    )
    collector.close()
    return collector.session_dir


def _run(*args: str):
    return CliRunner().invoke(app, list(args))


def test_replay_prints_metrics(session_dir) -> None:
    result = _run("gaze", "replay", str(session_dir))
    assert result.exit_code == 0, result.output

    output = result.output
    assert "cli-session" in output
    assert "2 events" in output
    for label in (
        "candidate_recall@3",
        "top1",
        "top3",
        "hit@25",
        "hit@50",
        "hit@100",
        "misclicks/h",
        "abstention",
        "actions/correction",
        "baseline_top1",
    ):
        assert label in output


def test_replay_reports_corrupt_session(session_dir) -> None:
    (session_dir / "events.jsonl").write_text(
        json.dumps({"session_id": "cli-session", "ts_ns": "yesterday"}) + "\n",
        encoding="utf-8",
    )
    result = _run("gaze", "replay", str(session_dir))
    assert result.exit_code == 1
    assert "error:" in result.output
    assert "ts_ns" in result.output


def test_replay_rejects_missing_directory(tmp_path) -> None:
    result = _run("gaze", "replay", str(tmp_path / "absent"))
    assert result.exit_code != 0


def test_gaze_group_is_registered() -> None:
    result = _run("gaze", "--help")
    assert result.exit_code == 0
    assert "replay" in result.output
