"""Configuration schema and migration-aware persistence."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from pathlib import Path

from keyless.config.migrations import ensure_migrated
from keyless.config.paths import current_paths, default_paths


class ConfigValidationError(ValueError):
    """One or more settings failed their spec's type, option or range check."""

    def __init__(self, errors: dict[str, str]) -> None:
        self.errors = dict(errors)
        detail = "; ".join(f"{key}: {message}" for key, message in sorted(self.errors.items()))
        super().__init__(f"invalid configuration ({detail})")


DEFAULT_CAM1_ID = "/dev/v4l/by-id/usb-Ruision_UVC_Camera_20200623-video-index0"
DEFAULT_CAM2_ID = "/dev/v4l/by-id/usb-Ruision_UVC_Camera_20200623-video-index1"

_PATHS = default_paths()

CONFIG_DIR = _PATHS.config_dir
CACHE_DIR = _PATHS.cache_dir

# Kept as import-time constants for CLI option defaults and existing imports.
# New code should use `current_paths()` so `KEYLESS_HOME` applies.
DEFAULT_CONFIG_PATH = _PATHS.settings_path
DEFAULT_LANDMARKER_MODEL_PATH = _PATHS.landmarker_path

FACE_LANDMARKER_URL = (
    "https://storage.googleapis.com/mediapipe-models/face_landmarker/"
    "face_landmarker/float16/1/face_landmarker.task"
)

# Retired STT assets (see models.catalog). Their on-disk config values are
# replaced with the current defaults at load time so the app never points at
# a model it no longer ships.
_RETIRED_STT_MODEL_IDS = frozenset({"parakeet-tdt-0.6b-v2"})

# Models replaced by an upgrade. Their files stay on disk (reversible), but the
# selection moves to the English-only default.
_UPGRADED_STT_MODEL_IDS = {"parakeet-tdt-0.6b-v3": "parakeet-unified-en-0.6b"}


def _normalize_retired_stt(data: dict) -> None:
    model = data.get("stt_model_id")
    if model in _RETIRED_STT_MODEL_IDS:
        data["stt_model_id"] = AppConfig.__dataclass_fields__["stt_model_id"].default
        data["stt_quantization"] = "int8"
        data["stt_provider"] = "auto"
    elif model in _UPGRADED_STT_MODEL_IDS:
        data["stt_model_id"] = _UPGRADED_STT_MODEL_IDS[model]


@dataclass
class AppConfig:
    """Persistent user configuration for keyless."""

    camera_mode: str = "auto"
    camera_backend: str = "v4l2"
    # Discrete input actions: "native" (uinput/CGEvent) or "cua" (pinned
    # cua-driver binary for clicks/type/scroll/hotkeys). The macOS eye cursor
    # uses cua-driver's independent overlay when gaze_cursor_overlay is on.
    action_backend: str = "native"
    transcript_overlay: bool = False
    cam1_by_id: str = DEFAULT_CAM1_ID
    cam2_by_id: str = DEFAULT_CAM2_ID
    frame_width: int = 1280
    frame_height: int = 720
    fps: int = 30
    # Auto exposure adapts to room light; the explicit exposure/gain values below are only
    # applied when cam_auto_exposure is disabled.
    cam_auto_exposure: bool = True
    cam1_exposure: int = 300
    cam1_gain: int = 180
    cam2_exposure: int = 300
    cam2_gain: int = 160
    blink_threshold: float = 0.55
    use_gpu: bool = True
    # Phase 2: audio pop-click, speech-to-text, and LLM routing
    ptt_hotkey: str = "KEY_RIGHTALT"
    # D10: Parakeet is the only STT engine.
    stt_model_id: str = "parakeet-unified-en-0.6b"
    # Pinned to the model asset; not user-configurable.
    stt_quantization: str = "int8"
    # auto = CUDA when the pinned runtime exposes it, otherwise CPU.
    stt_provider: str = "auto"
    llm_backend: str = "auto"
    llm_provider: str = "auto"
    llm_preset: str = "openai"
    llm_model: str = ""
    acp_agent_id: str = "opencode"
    llm_reasoning_effort: str = "low"
    browser_planner_preset: str = ""
    water_url: str = "http://127.0.0.1:8000"
    water_model: str = "OhRats/Qwen3.5-9B-Water"
    ollama_model: str = "qwen2.5-coder:7b"
    gemini_model: str = "gemini-2.5-flash"
    pop_min_peak: float = 0.25
    pop_min_rms: float = 0.032
    audio_device: int | str | None = None
    # Phase 3: gaze overlay + voice grounding & always-on VAD
    gaze_cursor_control: bool = False
    # Gaze v2 Phase 0/1: opt-in local session recording.
    gaze_collect_enabled: bool = False
    gaze_collect_redact_text: bool = False
    # macOS: draw eye-driven motion on cua-driver's per-session agent cursor
    # (click-through overlay) instead of warping the real mouse pointer.
    # Unavailable platforms keep their existing pointer behavior.
    gaze_cursor_overlay: bool = True
    # "all" tracks every connected display; "selected" restricts the layout,
    # predictions, eye cursor, and click labels to `display_connector`
    # (falling back to the primary display when unset or disconnected).
    display_mode: str = "all"
    display_connector: str = ""
    dev_active_monitor_border: bool = False
    gaze_vlm_enabled: bool = True
    gaze_vlm_provider: str = "auto"
    gaze_vlm_preset: str = "openai"
    gaze_vlm_model: str = "gemma4:e4b"
    gaze_vlm_remote_consent: bool = False
    gaze_crop_w: int = 680
    gaze_crop_h: int = 480
    gaze_keyword_threshold: float = 82.0
    always_on_voice: bool = True
    enable_pop_click: bool = False
    require_command_prefix: bool = False
    wake_word_enabled: bool = False
    firefox_bridge_enabled: bool = True
    firefox_bridge_port: int = 8765
    # Phase 4: Silent public mode (long blink + subtle head angles + screen-aware LLM, no speech)
    silent_blink_mode: bool = False
    blink_require_both_eyes: bool = True
    blink_enable_double_blink: bool = False
    blink_close_threshold: float = 0.45
    blink_open_threshold: float = 0.25
    blink_yes_min_ms: float = 260.0
    blink_yes_max_ms: float = 1400.0
    blink_dwell_propose_ms: float = 900.0
    head_gestures_enabled: bool = True
    head_yaw_threshold_deg: float = 7.5
    head_pitch_threshold_deg: float = 6.0
    head_gesture_min_ms: float = 60.0
    head_gesture_max_ms: float = 1100.0
    head_invert_yaw: bool = False
    head_invert_pitch: bool = False
    # Phase 4: Local Underdog-Woof TTS & t3code-style update checks
    tts_enabled: bool = False
    sound_effects: bool = True
    tts_voice: str = "juno"
    tts_onboarding_help: bool = True
    tts_speak_replies: bool = True
    auto_update_checks: bool = True
    update_channel: str = "stable"
    skipped_update_version: str = ""

    def __post_init__(self) -> None:
        errors = self.validate()
        if errors:
            raise ConfigValidationError(errors)

    def validate(self) -> dict[str, str]:
        """Return ``{key: message}`` for every field that violates its spec."""
        from keyless.config.specs import spec_for

        errors: dict[str, str] = {}
        for key in self.__dataclass_fields__:
            spec = spec_for(key)
            if spec is None:
                continue
            error = spec.validate(getattr(self, key), check_options=False)
            if error is not None:
                errors[key] = error
        return errors

    @classmethod
    def from_mapping(cls, data: Mapping[str, object], *, strict: bool = False) -> AppConfig:
        """Build a config from persisted keys.

        Unknown keys are ignored. With ``strict`` a bad value raises
        :class:`ConfigValidationError`; otherwise it falls back to the field
        default so a hand-edited file cannot stop the app from starting.
        """
        from keyless.config.specs import spec_for

        cleaned = {key: value for key, value in data.items() if key in cls.__dataclass_fields__}
        _normalize_retired_stt(cleaned)
        errors: dict[str, str] = {}
        for key, value in cleaned.items():
            spec = spec_for(key)
            if spec is None:
                continue
            error = spec.validate(value, check_options=strict)
            if error is not None:
                errors[key] = error
        if errors and strict:
            raise ConfigValidationError(errors)
        for key in errors:
            spec = spec_for(key)
            assert spec is not None
            cleaned[key] = spec.default
        return cls(**cleaned)

    def save(self, path: Path | None = None) -> None:
        target = Path(path) if path is not None else current_paths().settings_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(asdict(self), indent=2) + "\n")

    @classmethod
    def load(cls, path: Path | None = None) -> AppConfig:
        if path is None:
            paths = current_paths()
            try:
                ensure_migrated(paths)
            except OSError:
                # A read-only config directory must not prevent startup; the legacy
                # file below is still readable.
                pass
            target = paths.settings_path
            if not target.exists() and paths.legacy_settings_path.exists():
                target = paths.legacy_settings_path
        else:
            target = Path(path)
        if not target.exists():
            return cls()
        return cls.from_mapping(json.loads(target.read_text()))

