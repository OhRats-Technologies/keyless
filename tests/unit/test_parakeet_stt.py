"""The pinned Unified asset, its generated sidecars, and the sounds-like correction."""

from __future__ import annotations

from keyless.models.catalog import PARAKEET_UNIFIED
from keyless.voice.stt import vocabulary
from keyless.voice.stt.parakeet import prepare_model_dir


def test_prepare_unified_writes_nemo_config_and_vocab(tmp_path):
    prepare_model_dir(tmp_path, "parakeet-unified-en-0.6b")
    config = (tmp_path / "config.json").read_text(encoding="utf-8")
    assert '"model_type":"nemo-conformer-rnnt"' in config
    lines = (tmp_path / "vocab.txt").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1025
    assert lines[-1] == "<blk> 1024"


def test_prepare_only_applies_to_unified(tmp_path):
    prepare_model_dir(tmp_path, "parakeet-tdt-0.6b-v3")
    assert list(tmp_path.iterdir()) == []


def test_unified_asset_pins_files_across_repos():
    urls = {f.name: PARAKEET_UNIFIED.url(f) for f in PARAKEET_UNIFIED.files}
    assert "bobNight/parakeet-unified-en-0.6b-onnx" in urls["encoder-model.int8.onnx"]
    assert "eschmidbauer/parakeet-unified-en-0.6b-onnx" in urls["tokenizer.model"]
    assert "istupakov/parakeet-tdt-0.6b-v3-onnx" in urls["nemo128.onnx"]


def test_vocabulary_rewrites_sounds_like_to_the_term():
    assert vocabulary.correct("Go to Yuho zone.") == "Go to uOZone."
    assert vocabulary.correct("open uo zone") == "open uOZone"
    assert vocabulary.correct("your zone of the city") == "your zone of the city"


def test_vocabulary_maps_cocoa_melon():
    assert vocabulary.correct("Open YouTube and play Cocoa Melon.") == "Open YouTube and play Cocomelon."


def test_vocabulary_maps_more_cocomelon_mishearings():
    assert vocabulary.correct("Open CoComello") == "Open Cocomelon"
    assert vocabulary.correct("play Coke Melon") == "play Cocomelon"
