"""Contract tests for the settings registry and patch validation."""

from __future__ import annotations

import json
import tempfile
from pathlib import Path

import pytest
from hypothesis import given, strategies as st

from keyless.config.migrations import ensure_migrated
from keyless.config.paths import HOME_ENV, default_paths
from keyless.config.schema import AppConfig, ConfigValidationError
from keyless.config.specs import (
    SETTING_SPECS,
    SettingSpec,
    spec_for,
    specs_by_key,
    validate_patch,
)


def _value_strategy(spec: SettingSpec):
    if spec.value_type == "bool":
        return st.booleans()
    if spec.value_type == "int":
        return st.integers(min_value=int(spec.minimum), max_value=int(spec.maximum))
    if spec.value_type == "float":
        return st.floats(
            min_value=spec.minimum,
            max_value=spec.maximum,
            allow_nan=False,
            allow_infinity=False,
        )
    if spec.value_type == "int_or_str_or_none":
        return st.one_of(st.none(), st.integers(min_value=0, max_value=65535), st.text(max_size=20))
    if spec.options is not None:
        return st.sampled_from(spec.options)
    return st.text(max_size=40)


CONFIG_STRATEGY = st.builds(
    AppConfig, **{spec.key: _value_strategy(spec) for spec in SETTING_SPECS}
)


def test_config_package_imports_only_itself() -> None:
    import ast

    config_dir = Path(__file__).resolve().parents[2] / "src" / "keyless" / "config"
    for module in config_dir.glob("*.py"):
        tree = ast.parse(module.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                if node.module.startswith("keyless"):
                    assert node.module.startswith("keyless.config"), (module.name, node.module)
            elif isinstance(node, ast.Import):
                for alias in node.names:
                    if alias.name.startswith("keyless"):
                        assert alias.name.startswith("keyless.config"), (module.name, alias.name)


def test_every_appconfig_field_has_exactly_one_spec() -> None:
    fields = AppConfig.__dataclass_fields__
    keys = [spec.key for spec in SETTING_SPECS]
    assert len(keys) == len(set(keys))
    assert set(keys) == set(fields)


def test_spec_defaults_match_appconfig_defaults() -> None:
    cfg = AppConfig()
    for spec in SETTING_SPECS:
        assert spec.default == getattr(cfg, spec.key), spec.key


def test_registry_lookup_helpers() -> None:
    by_key = specs_by_key()
    assert len(by_key) == len(SETTING_SPECS)
    assert spec_for("fps") is by_key["fps"]
    assert spec_for("not_a_setting") is None


def test_spec_as_dict_is_json_serializable() -> None:
    payload = [spec.as_dict() for spec in SETTING_SPECS]
    encoded = json.dumps(payload)
    decoded = json.loads(encoded)
    assert len(decoded) == len(SETTING_SPECS)
    assert decoded[0]["platforms"] == ["all"]


def test_validate_patch_accepts_valid_values() -> None:
    assert validate_patch({}) == {}
    assert validate_patch({"tts_enabled": True}) == {}
    assert validate_patch({"fps": 60}) == {}
    assert validate_patch({"blink_threshold": 0.4}) == {}
    assert validate_patch({"blink_threshold": 1}) == {}
    assert validate_patch({"camera_mode": "stereo"}) == {}
    assert validate_patch({"llm_provider": "ollama"}) == {}
    assert validate_patch({"audio_device": 3}) == {}
    assert validate_patch({"audio_device": "USB microphone"}) == {}
    assert validate_patch({"audio_device": None}) == {}


def test_validate_patch_rejects_wrong_types() -> None:
    assert "fps" in validate_patch({"fps": "sixty"})
    assert "fps" in validate_patch({"fps": True})
    assert "fps" in validate_patch({"fps": 30.5})
    assert "fps" in validate_patch({"fps": None})
    assert "tts_enabled" in validate_patch({"tts_enabled": 1})
    assert "tts_enabled" in validate_patch({"tts_enabled": "yes"})
    assert "blink_threshold" in validate_patch({"blink_threshold": True})
    assert "llm_model" in validate_patch({"llm_model": 7})
    assert "audio_device" in validate_patch({"audio_device": 1.5})
    assert "audio_device" in validate_patch({"audio_device": True})
    assert "audio_device" in validate_patch({"audio_device": ["hw:0"]})


def test_validate_patch_rejects_out_of_range_numbers() -> None:
    assert "fps" in validate_patch({"fps": 0})
    assert "fps" in validate_patch({"fps": 1000})
    assert "blink_threshold" in validate_patch({"blink_threshold": 1.5})
    assert "gaze_keyword_threshold" in validate_patch({"gaze_keyword_threshold": -1})
    assert "firefox_bridge_port" in validate_patch({"firefox_bridge_port": 70000})


def test_validate_patch_rejects_non_finite_floats() -> None:
    # NaN compares false against every bound, so only an explicit finiteness
    # check can stop it from being persisted.
    assert "blink_threshold" in validate_patch({"blink_threshold": float("nan")})
    assert "blink_threshold" in validate_patch({"blink_threshold": float("inf")})
    assert "blink_threshold" in validate_patch({"blink_threshold": float("-inf")})
    assert "pop_min_rms" in validate_patch({"pop_min_rms": float("nan")})


def test_validate_patch_rejects_bad_options() -> None:
    assert "camera_mode" in validate_patch({"camera_mode": "triple"})
    assert "camera_backend" in validate_patch({"camera_backend": "gstreamer"})
    assert "action_backend" in validate_patch({"action_backend": "robot"})
    assert "update_channel" in validate_patch({"update_channel": "nightly"})


def test_validate_patch_rejects_unknown_keys() -> None:
    errors = validate_patch({"nope": 1, "tts_enabled": True})
    assert errors == {"nope": "unknown setting"}


def test_live_and_restart_classification() -> None:
    assert spec_for("tts_enabled").apply == "live"
    assert spec_for("audio_device").apply == "live"
    assert spec_for("llm_provider").apply == "live"
    assert spec_for("fps").apply == "restart"
    assert spec_for("camera_mode").apply == "restart"
    assert spec_for("camera_backend").apply == "restart"
    assert spec_for("stt_provider").apply == "restart"
    assert spec_for("gaze_cursor_overlay").platforms == ("linux", "macos")
    assert spec_for("camera_backend").platforms == ("linux",)


def test_setting_spec_is_frozen() -> None:
    spec = spec_for("fps")
    assert isinstance(spec, SettingSpec)
    with pytest.raises(Exception):
        spec.key = "other"  # type: ignore[misc]


def test_setting_spec_smart_constructor_rejects_inconsistent_definitions() -> None:
    base = dict(
        key="sample",
        value_type="str",
        default="a",
        label="Sample",
        help_text="",
        group="Group",
        control="select",
    )
    with pytest.raises(ValueError):
        SettingSpec(**base, options=None)
    with pytest.raises(ValueError):
        SettingSpec(**{**base, "default": "b"}, options=("a",))
    with pytest.raises(ValueError):
        SettingSpec(**{**base, "value_type": "money"})
    with pytest.raises(ValueError):
        SettingSpec(
            "sample",
            "int",
            5,
            "Sample",
            "",
            "Group",
            "number",
            None,
            10,
            1,
        )


def test_appconfig_smart_constructor_validates_every_field() -> None:
    with pytest.raises(ConfigValidationError) as out_of_range:
        AppConfig(fps=0)
    assert "fps" in out_of_range.value.errors
    with pytest.raises(ConfigValidationError):
        AppConfig(blink_threshold=float("nan"))
    with pytest.raises(ConfigValidationError):
        AppConfig(tts_enabled="yes")  # type: ignore[arg-type]
    assert AppConfig(fps=60).fps == 60


def test_from_mapping_is_strict_on_request_and_lenient_on_load() -> None:
    with pytest.raises(ConfigValidationError) as bad:
        AppConfig.from_mapping({"fps": "fast", "camera_mode": "triple"}, strict=True)
    assert set(bad.value.errors) == {"fps", "camera_mode"}

    repaired = AppConfig.from_mapping({"fps": "fast", "unknown_key": 1})
    assert repaired.fps == AppConfig().fps

    # A custom key outside the picker's suggestions is legitimate on disk.
    custom = AppConfig.from_mapping({"ptt_hotkey": "KEY_F8"})
    assert custom.ptt_hotkey == "KEY_F8"


def test_retired_stt_defaults_migrate_only_for_retired_models() -> None:
    retired = AppConfig.from_mapping(
        {
            "stt_model_id": "parakeet-tdt-0.6b-v2",
            "stt_quantization": "fp32",
            "stt_provider": "cuda",
        }
    )
    default = AppConfig()
    assert retired.stt_model_id == default.stt_model_id
    assert retired.stt_quantization == "int8"
    assert retired.stt_provider == "auto"

    upgraded = AppConfig.from_mapping(
        {"stt_model_id": "parakeet-tdt-0.6b-v3", "stt_provider": "cpu"}
    )
    assert upgraded.stt_model_id == default.stt_model_id
    assert upgraded.stt_provider == "cpu"

    current = AppConfig.from_mapping(
        {"stt_model_id": "parakeet-unified-en-0.6b", "stt_provider": "cpu"}
    )
    assert current.stt_model_id == "parakeet-unified-en-0.6b"
    assert current.stt_provider == "cpu"


@given(CONFIG_STRATEGY)
def test_config_load_dump_round_trip(config: AppConfig) -> None:
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "settings.json"
        config.save(path)
        assert AppConfig.load(path) == config


@given(st.text(alphabet=st.characters(blacklist_characters="\r", blacklist_categories=("Cs",)), max_size=400))
def test_migration_is_idempotent(content: str) -> None:
    with tempfile.TemporaryDirectory() as directory:
        paths = default_paths(env={HOME_ENV: directory}, platform_name="linux")
        paths.ensure_directories()
        paths.legacy_settings_path.write_text(content)

        ensure_migrated(paths)
        migrated = paths.settings_path.read_text()

        second = ensure_migrated(paths)
        assert not second.changed
        assert not second.marker_written
        assert paths.settings_path.read_text() == migrated

        forced = ensure_migrated(paths, force=True)
        assert not forced.changed
        assert paths.settings_path.read_text() == migrated
        assert paths.legacy_settings_path.read_text() == content
