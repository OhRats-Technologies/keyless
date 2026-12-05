"""Contract tests for the native MLX-VLM provider and selection routing."""

from __future__ import annotations

from pathlib import Path

import pytest

from keyless.config.schema import AppConfig
from keyless.models.providers import selection as sel
from keyless.models.providers.base import ProviderState
from keyless.models.providers.mlx_vlm import MlxVlmProvider, resolve_local_mlx_model
from keyless.models.providers.mlx_worker import _strip_think


def test_strip_think_extracts_reasoning_and_answer() -> None:
    reason, ans = _strip_think("<think>Step 1: check color.</think>The button is green.")
    assert reason == "Step 1: check color."
    assert ans == "The button is green."

    reason2, ans2 = _strip_think("No tags here.")
    assert reason2 == ""
    assert ans2 == "No tags here."

    reason3, ans3 = _strip_think("Implicit start</think>Final answer.")
    assert reason3 == "Implicit start"
    assert ans3 == "Final answer."


def test_resolve_local_mlx_model_finds_direct_dir(tmp_path: Path) -> None:
    model_dir = tmp_path / "LFM3-VL-2B-MLX-4bit"
    model_dir.mkdir()
    (model_dir / "config.json").write_text("{}")
    assert resolve_local_mlx_model(str(model_dir)) == model_dir


def test_provider_status_reports_missing_runtime_or_model(tmp_path: Path) -> None:
    p_no_py = MlxVlmProvider(tmp_path, python_bin=tmp_path / "missing-python")
    assert p_no_py.status().state is ProviderState.NOT_INSTALLED

    fake_py = tmp_path / "python"
    fake_py.write_text("")
    p_no_dir = MlxVlmProvider(tmp_path / "missing-model", python_bin=fake_py)
    assert p_no_dir.status().state is ProviderState.MODEL_MISSING

    p_ok = MlxVlmProvider(tmp_path, python_bin=fake_py)
    assert p_ok.status().state is ProviderState.READY


def test_selection_prefers_native_mlx_for_lmstudio_mlx_model(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    model_dir = tmp_path / "LFM3-VL-2B-MLX-4bit"
    model_dir.mkdir()
    (model_dir / "config.json").write_text("{}")
    fake_py = tmp_path / "python"
    fake_py.write_text("")

    monkeypatch.setattr(sel, "find_d1_python", lambda: fake_py)
    monkeypatch.setattr(sel, "resolve_local_mlx_model", lambda _hint: model_dir)

    cfg = AppConfig(
        llm_provider="openai_compat",
        llm_preset="lmstudio",
        llm_model="lfm3-vl-2b-mlx",
    )
    chosen = sel.text_selection(cfg)
    assert isinstance(chosen, sel.MlxVlmSelection)
    assert chosen.model_path == str(model_dir)
