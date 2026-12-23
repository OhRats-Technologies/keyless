"""Typed metadata for every ``AppConfig`` field.

One ``SettingSpec`` describes one setting for every shell: its label, group,
editor control, valid range/options, and whether a change needs a daemon
restart. The control plane derives its allow-list and validation from this
registry, so a field added to ``AppConfig`` without a spec fails the coverage
test instead of becoming silently unpatchable.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from keyless.config.presets import preset_ids
from keyless.config.schema import (
    DEFAULT_CAM1_ID,
    DEFAULT_CAM2_ID,
    AppConfig,
)

ALL_PLATFORMS: tuple[str, ...] = ("all",)

_KNOWN_VALUE_TYPES = frozenset({"bool", "int", "float", "str", "int_or_str_or_none"})
_KNOWN_CONTROLS = frozenset({"toggle", "number", "select", "text", "camera", "microphone"})
_KNOWN_APPLY = frozenset({"live", "restart"})

# Verified against the code that consumes them; see the module docstring of
# each consumer before changing these sets.
_CAMERA_MODES = ("auto", "mono", "stereo")
_CAMERA_BACKENDS = ("v4l2", "pipewire")
_ACTION_BACKENDS = ("native", "cua")
_STT_QUANTIZATIONS = ("int8",)
_STT_PROVIDERS = ("auto", "cpu", "cuda")
_STT_MODELS = ("parakeet-unified-en-0.6b",)
# evdev key codes users actually reach for; the picker stores the code name.
_PTT_KEYS = (
    "KEY_RIGHTCTRL",
    "KEY_LEFTCTRL",
    "KEY_RIGHTALT",
    "KEY_LEFTALT",
    "KEY_RIGHTSHIFT",
    "KEY_SPACE",
    "KEY_F6",
)
_TTS_VOICES = ("juno", "mira")
_LLM_BACKENDS = ("auto", "water", "ollama", "gemini", "openai_compat", "acp")
_LLM_PROVIDERS = ("auto", "water", "ollama", "gemini", "openai_compat", "acp")
_LLM_PRESETS = preset_ids()
_GAZE_VLM_PROVIDERS = ("auto", "water", "ollama", "openai_compat", "acp")
_UPDATE_CHANNELS = ("stable", "prerelease")


@dataclass(frozen=True)
class SettingSpec:
    """One editable setting, shared by the settings UI and HTTP clients."""

    key: str
    value_type: str
    default: object
    label: str
    help_text: str
    group: str
    control: str
    options: tuple[str, ...] | None = None
    minimum: float | None = None
    maximum: float | None = None
    apply: str = "live"
    platforms: tuple[str, ...] = field(default=ALL_PLATFORMS)
    # Hidden specs stay patchable through the control plane but are not shown
    # in any Settings surface: they are pinned by the app (model assets) or
    # internal bookkeeping the user never edits directly.
    hidden: bool = False
    # Key of a boolean parent setting. The row is only shown while that parent
    # is enabled; the parent toggle owns the child rows' visibility.
    visible_when: str | None = None

    def __post_init__(self) -> None:
        if not self.key or not self.label:
            raise ValueError("setting spec needs a key and a label")
        if self.value_type not in _KNOWN_VALUE_TYPES:
            raise ValueError(f"{self.key}: unsupported value type {self.value_type!r}")
        if self.control not in _KNOWN_CONTROLS:
            raise ValueError(f"{self.key}: unsupported control {self.control!r}")
        if self.apply not in _KNOWN_APPLY:
            raise ValueError(f"{self.key}: unsupported apply mode {self.apply!r}")
        if (self.control == "select") != (self.options is not None):
            raise ValueError(f"{self.key}: only select controls carry options")
        if self.options is not None and not self.options:
            raise ValueError(f"{self.key}: select control needs at least one option")
        if self.minimum is not None and self.maximum is not None and self.minimum > self.maximum:
            raise ValueError(f"{self.key}: minimum exceeds maximum")
        error = self.validate(self.default)
        if error is not None:
            raise ValueError(f"{self.key}: invalid default ({error})")

    def validate(self, value: object, *, check_options: bool = True) -> str | None:
        """Return why ``value`` is invalid for this setting, or ``None``.

        ``check_options`` is off when loading a hand-edited file so a key or
        path that is merely outside the picker's suggestions still loads.
        """
        if self.value_type == "bool":
            if not isinstance(value, bool):
                return "expected a boolean"
            return None
        if self.value_type == "int":
            if isinstance(value, bool) or not isinstance(value, int):
                return "expected an integer"
        elif self.value_type == "float":
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return "expected a number"
            if not math.isfinite(value):
                return "expected a finite number"
        elif self.value_type == "str":
            if not isinstance(value, str):
                return "expected a string"
        elif self.value_type == "int_or_str_or_none":
            if value is None:
                return None
            if isinstance(value, bool) or not isinstance(value, (int, str)):
                return "expected an integer, a string, or null"
            return None
        else:
            return f"unsupported value type {self.value_type!r}"
        if check_options and self.options is not None and value not in self.options:
            return f"expected one of {', '.join(self.options)}"
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if self.minimum is not None and value < self.minimum:
                return f"must be at least {self.minimum:g}"
            if self.maximum is not None and value > self.maximum:
                return f"must be at most {self.maximum:g}"
        return None

    def as_dict(self) -> dict[str, object]:
        return {
            "key": self.key,
            "value_type": self.value_type,
            "default": self.default,
            "label": self.label,
            "help_text": self.help_text,
            "group": self.group,
            "control": self.control,
            "options": list(self.options) if self.options is not None else None,
            "minimum": self.minimum,
            "maximum": self.maximum,
            "apply": self.apply,
            "platforms": list(self.platforms),
            "hidden": self.hidden,
            "visible_when": self.visible_when,
        }


def _bool(key: str, default: bool, label: str, help_text: str, group: str, *, apply: str = "live", platforms: tuple[str, ...] = ALL_PLATFORMS, hidden: bool = False, visible_when: str | None = None) -> SettingSpec:
    return SettingSpec(key, "bool", default, label, help_text, group, "toggle", None, None, None, apply, platforms, hidden, visible_when)


def _int(key: str, default: int, label: str, help_text: str, group: str, *, minimum: float, maximum: float, apply: str = "live", platforms: tuple[str, ...] = ALL_PLATFORMS, hidden: bool = False, visible_when: str | None = None) -> SettingSpec:
    return SettingSpec(key, "int", default, label, help_text, group, "number", None, minimum, maximum, apply, platforms, hidden, visible_when)


def _float(key: str, default: float, label: str, help_text: str, group: str, *, minimum: float, maximum: float, apply: str = "live", platforms: tuple[str, ...] = ALL_PLATFORMS, hidden: bool = False, visible_when: str | None = None) -> SettingSpec:
    return SettingSpec(key, "float", default, label, help_text, group, "number", None, minimum, maximum, apply, platforms, hidden, visible_when)


def _select(key: str, default: str, label: str, help_text: str, group: str, options: tuple[str, ...], *, apply: str = "live", platforms: tuple[str, ...] = ALL_PLATFORMS, hidden: bool = False, visible_when: str | None = None) -> SettingSpec:
    return SettingSpec(key, "str", default, label, help_text, group, "select", options, None, None, apply, platforms, hidden, visible_when)


def _text(key: str, default: str, label: str, help_text: str, group: str, *, control: str = "text", apply: str = "live", platforms: tuple[str, ...] = ALL_PLATFORMS, hidden: bool = False, visible_when: str | None = None) -> SettingSpec:
    return SettingSpec(key, "str", default, label, help_text, group, control, None, None, None, apply, platforms, hidden, visible_when)


SETTING_SPECS: tuple[SettingSpec, ...] = (
    # --- Cameras -------------------------------------------------------
    _select("camera_mode", "auto", "Camera setup", "Auto uses one or two; mono and stereo force the count.", "Cameras", _CAMERA_MODES, apply="restart"),
    _select("camera_backend", "v4l2", "Camera backend", "Shares a camera another app already opened.", "Cameras", _CAMERA_BACKENDS, apply="restart", platforms=("linux",)),
    _text("cam1_by_id", DEFAULT_CAM1_ID, "Primary camera", "The first camera.", "Cameras", control="camera", apply="restart"),
    _text("cam2_by_id", DEFAULT_CAM2_ID, "Secondary camera", "The optional second camera.", "Cameras", control="camera", apply="restart"),
    _bool("cam_auto_exposure", True, "Automatic exposure", "Adapt to room light.", "Cameras", apply="restart"),
    # --- Voice & audio -------------------------------------------------
    _select("ptt_hotkey", "KEY_RIGHTALT", "Push-to-talk key", "Optional legacy key if push-to-talk is explicitly requested via CLI.", "Voice & audio", _PTT_KEYS, hidden=True),
    _select("stt_model_id", "parakeet-unified-en-0.6b", "Speech model", "Offline speech model.", "Voice & audio", _STT_MODELS, apply="restart", hidden=True),
    _select("stt_quantization", "int8", "Speech precision", "Precision of the speech model.", "Voice & audio", _STT_QUANTIZATIONS, apply="restart", hidden=True),
    _select("stt_provider", "auto", "Speech device", "Compute for speech.", "Voice & audio", _STT_PROVIDERS, apply="restart", hidden=True),
    SettingSpec("audio_device", "int_or_str_or_none", None, "Microphone", "Input for speech.", "Voice & audio", "microphone"),
    _bool("always_on_voice", True, "Always-on voice", "Hands-free continuous listening with no push-to-talk key.", "Voice & audio"),
    _bool("enable_pop_click", False, "Mouth-pop clicks", "A mouth pop counts as a click.", "Voice & audio"),
    _bool("require_command_prefix", False, "Require command prefix", "Legacy flag (all natural speech now routes directly to the LLM).", "Voice & audio", hidden=True),
    _bool("wake_word_enabled", False, "Wake word", "Require saying \"Hey Keyless\" before speaking in shared rooms.", "Voice & audio", visible_when="always_on_voice"),
    _bool("sound_effects", True, "Click sounds", "A click when listening starts and stops.", "Voice & audio"),
    _bool("tts_enabled", False, "Spoken replies", "Speak short replies.", "Voice & audio"),
    _select("tts_voice", "juno", "Voice", "Local voice.", "Voice & audio", _TTS_VOICES, visible_when="tts_enabled"),
    _bool("tts_onboarding_help", True, "Speak setup hints", "Read setup hints aloud.", "Voice & audio", visible_when="tts_enabled"),
    _bool("tts_speak_replies", True, "Speak every reply", "Speak assistant replies.", "Voice & audio", visible_when="tts_enabled"),
    # --- Language model ------------------------------------------------
    _select("llm_backend", "auto", "Backend", "Preferred text-model backend.", "Language model", _LLM_BACKENDS),
    _select("llm_provider", "auto", "Provider", "Explicit provider; auto detects it.", "Language model", _LLM_PROVIDERS),
    _select("llm_preset", "openai", "API preset", "Endpoint preset.", "Language model", _LLM_PRESETS),
    _select("browser_planner_preset", "", "Browser planner", "Preset for browser tasks; empty uses the language model.", "Language model", ("",) + _LLM_PRESETS, apply="restart"),
    _text("llm_model", "", "Model", "Model id; empty uses the preset.", "Language model"),
    _text("acp_agent_id", "opencode", "ACP agent", "Agent id for the acp provider.", "Language model"),
    _select("llm_reasoning_effort", "low", "Reasoning effort", "Thinking depth; low is fastest.", "Language model", ("default", "none", "low", "medium", "high", "xhigh")),
    _text("water_url", "http://127.0.0.1:8000", "Water server URL", "Local OhRats Water GPU inference server URL.", "Language model"),
    _text("water_model", "OhRats/Qwen3.5-9B-Water", "Water model", "Default Water checkpoint (e.g. OhRats/Qwen3.5-9B-Water 4.0b).", "Language model"),
    _text("ollama_model", "qwen2.5-coder:7b", "Ollama model", "Default local model.", "Language model"),
    _text("gemini_model", "gemini-2.5-flash", "Gemini model", "Default Gemini model.", "Language model"),
    # --- Gaze & cursor -------------------------------------------------
    _bool("gaze_cursor_control", False, "Gaze cursor control", "Let gaze move the pointer to the target.", "Gaze & cursor"),
    _bool("gaze_collect_enabled", False, "Record gaze sessions", "Save clicks and screen outlines for replay.", "Gaze & cursor", apply="restart"),
    _bool("gaze_collect_redact_text", False, "Redact recorded text", "Hide candidate text and transcripts in recordings.", "Gaze & cursor", apply="restart"),
    _bool("gaze_cursor_overlay", True, "Eye ring", "A click-through ring instead of the pointer.", "Gaze & cursor", platforms=("linux", "macos")),
    _select("display_mode", "all", "Screens", "Track every display, or one.", "Gaze & cursor", ("all", "selected"), apply="restart"),
    _text("display_connector", "", "Screen connector", "Connector of the tracked display; empty uses the primary.", "Gaze & cursor", apply="restart"),
    _bool("gaze_vlm_enabled", True, "Visual grounding", "Ground spoken references on screen.", "Gaze & cursor"),
    _select("gaze_vlm_provider", "auto", "Visual provider", "Provider for visual grounding.", "Gaze & cursor", _GAZE_VLM_PROVIDERS),
    _select("gaze_vlm_preset", "openai", "Visual API preset", "Endpoint preset for visual grounding.", "Gaze & cursor", _LLM_PRESETS),
    _text("gaze_vlm_model", "gemma4:e4b", "Visual model", "Model for visual grounding.", "Gaze & cursor"),
    _bool("gaze_vlm_remote_consent", False, "Allow remote screen crops", "Send screen crops to a remote model.", "Gaze & cursor"),
    # --- Silent mode ---------------------------------------------------
    _bool("silent_blink_mode", False, "Silent mode (Experimental)", "Control your computer in public with long blinks, subtle head angles, and screen-aware AI (mic and TTS off). Experimental: limited hardware testing.", "Silent mode", apply="restart"),
    _bool("head_gestures_enabled", True, "Head angle gestures", "Head Left: next option, Head Right: navigate, Head Up/Down: scroll.", "Silent mode", apply="restart", visible_when="silent_blink_mode"),
    _bool("blink_require_both_eyes", True, "Require both eyes for long blink", "Ignore single-eye winks when confirming with a long blink.", "Silent mode", apply="restart", visible_when="silent_blink_mode"),
    _bool("blink_enable_double_blink", False, "Allow double-blink reconsider", "Optional double-blink fallback; off by default so tired blinking never false-triggers.", "Silent mode", apply="restart", visible_when="silent_blink_mode"),
    _float("blink_close_threshold", 0.45, "Long-blink close threshold", "Bilateral blink score required to start a long blink.", "Silent mode", minimum=0.1, maximum=0.95, apply="restart", visible_when="silent_blink_mode"),
    _float("blink_open_threshold", 0.25, "Long-blink open threshold", "Blink score below which eyes count as open again.", "Silent mode", minimum=0.05, maximum=0.8, apply="restart", visible_when="silent_blink_mode"),
    _float("blink_yes_min_ms", 260.0, "Long-blink minimum (ms)", "Shortest deliberate blink that confirms an action.", "Silent mode", minimum=100.0, maximum=1500.0, apply="restart", visible_when="silent_blink_mode"),
    _float("blink_yes_max_ms", 1400.0, "Long-blink maximum (ms)", "Closures longer than this count as resting your eyes and are ignored.", "Silent mode", minimum=400.0, maximum=4000.0, apply="restart", visible_when="silent_blink_mode"),
    _float("blink_dwell_propose_ms", 900.0, "Gaze-dwell propose delay (ms)", "Auto-propose an action after gaze settles on a new area (0 disables).", "Silent mode", minimum=0.0, maximum=5000.0, apply="restart", visible_when="silent_blink_mode"),
    _float("head_yaw_threshold_deg", 7.5, "Head left/right angle (deg)", "Head turn angle from neutral required for Reconsider / Navigate.", "Silent mode", minimum=2.0, maximum=35.0, apply="restart", visible_when="silent_blink_mode"),
    _float("head_pitch_threshold_deg", 6.0, "Head up/down angle (deg)", "Head tilt angle from neutral required for Scroll Up / Down.", "Silent mode", minimum=2.0, maximum=30.0, apply="restart", visible_when="silent_blink_mode"),
    _float("head_gesture_min_ms", 60.0, "Head flick minimum (ms)", "Shortest head flick recognized as intentional.", "Silent mode", minimum=20.0, maximum=500.0, apply="restart", visible_when="silent_blink_mode"),
    _float("head_gesture_max_ms", 1100.0, "Head flick maximum (ms)", "Longer turns are treated as looking at another monitor, not a gesture.", "Silent mode", minimum=250.0, maximum=3000.0, apply="restart", visible_when="silent_blink_mode"),
    _bool("head_invert_yaw", False, "Invert head left/right", "Swap Head Left and Head Right directions.", "Silent mode", apply="restart", visible_when="silent_blink_mode"),
    _bool("head_invert_pitch", False, "Invert head up/down", "Swap Head Up and Head Down scroll directions.", "Silent mode", apply="restart", visible_when="silent_blink_mode"),
    # --- Privacy & updates ---------------------------------------------
    _bool("auto_update_checks", True, "Check for updates", "Check for releases in the background.", "Privacy & updates"),
    _select("update_channel", "stable", "Update channel", "Stable only, or include prereleases.", "Privacy & updates", _UPDATE_CHANNELS),
    _text("skipped_update_version", "", "Skipped version", "Version to stop reminding about.", "Privacy & updates", hidden=True),
    # --- Developer -----------------------------------------------------
    _bool("dev_active_monitor_border", False, "Active monitor border", "Green border around the monitor you look at.", "Developer", platforms=("linux",)),
    # --- Advanced ------------------------------------------------------
    _bool("transcript_overlay", False, "Transcript overlay", "Floating transcript while listening.", "Advanced"),
    _select("action_backend", "native", "Input backend", "Native input or the cua driver.", "Advanced", _ACTION_BACKENDS, apply="restart"),
    _int("frame_width", 1280, "Frame width", "Capture width in pixels.", "Advanced", minimum=160, maximum=7680, apply="restart"),
    _int("frame_height", 720, "Frame height", "Capture height in pixels.", "Advanced", minimum=120, maximum=4320, apply="restart"),
    _int("fps", 30, "Capture rate", "Frames per second.", "Advanced", minimum=1, maximum=240, apply="restart"),
    _int("cam1_exposure", 300, "Primary exposure", "Fixed exposure when auto exposure is off.", "Advanced", minimum=0, maximum=100000, apply="restart", platforms=("linux",)),
    _int("cam1_gain", 180, "Primary gain", "Fixed gain when auto exposure is off.", "Advanced", minimum=0, maximum=10000, apply="restart", platforms=("linux",)),
    _int("cam2_exposure", 300, "Secondary exposure", "Fixed exposure when auto exposure is off.", "Advanced", minimum=0, maximum=100000, apply="restart", platforms=("linux",)),
    _int("cam2_gain", 160, "Secondary gain", "Fixed gain when auto exposure is off.", "Advanced", minimum=0, maximum=10000, apply="restart", platforms=("linux",)),
    _float("blink_threshold", 0.55, "Blink threshold", "Eye-aspect ratio below which a blink counts.", "Advanced", minimum=0.0, maximum=1.0, apply="restart"),
    _bool("use_gpu", True, "Use GPU", "Use the GPU where available.", "Advanced", apply="restart"),
    _float("pop_min_peak", 0.25, "Pop peak floor", "Peak amplitude for a mouth pop.", "Advanced", minimum=0.0, maximum=1.0, apply="restart"),
    _float("pop_min_rms", 0.032, "Pop RMS floor", "RMS energy for a mouth pop.", "Advanced", minimum=0.0, maximum=1.0, apply="restart"),
    _int("gaze_crop_w", 680, "Gaze crop width", "Crop width sent to the visual model.", "Advanced", minimum=64, maximum=4096, apply="restart"),
    _int("gaze_crop_h", 480, "Gaze crop height", "Crop height sent to the visual model.", "Advanced", minimum=64, maximum=4096, apply="restart"),
    _float("gaze_keyword_threshold", 82.0, "Gaze keyword threshold", "Score needed to ground a keyword.", "Advanced", minimum=0.0, maximum=100.0, apply="restart"),
    _bool("firefox_bridge_enabled", True, "Browser extension bridge", "Local WebSocket bridge for Chrome and Firefox extensions.", "Advanced", apply="restart"),
    _int("firefox_bridge_port", 8765, "Firefox bridge port", "Loopback port.", "Advanced", minimum=1, maximum=65535, apply="restart"),
)

_BY_KEY: dict[str, SettingSpec] = {spec.key: spec for spec in SETTING_SPECS}


def specs_by_key() -> dict[str, SettingSpec]:
    """Return the registry keyed by setting name."""
    return dict(_BY_KEY)


def spec_for(key: str) -> SettingSpec | None:
    """Return the spec for ``key``, or ``None`` for an unknown setting."""
    return _BY_KEY.get(key)


def validate_patch(patch: dict[str, object]) -> dict[str, str]:
    """Validate a partial config update; returns ``{key: message}`` for bad keys."""
    errors: dict[str, str] = {}
    for key, value in patch.items():
        spec = _BY_KEY.get(key)
        if spec is None:
            errors[key] = "unknown setting"
            continue
        error = spec.validate(value)
        if error is not None:
            errors[key] = error
    return errors


def _assert_registry_matches_schema() -> None:
    fields = AppConfig.__dataclass_fields__
    keys = [spec.key for spec in SETTING_SPECS]
    if len(keys) != len(set(keys)):
        raise RuntimeError("duplicate setting keys in SETTING_SPECS")
    missing = sorted(set(fields) - set(keys))
    extra = sorted(set(keys) - set(fields))
    if missing or extra:
        raise RuntimeError(f"setting registry drift: missing={missing} extra={extra}")
    defaults = {spec.key: spec.default for spec in SETTING_SPECS}
    drifted = {key: value for key, value in defaults.items() if fields[key].default != value}
    if drifted:
        raise RuntimeError(f"setting defaults drift: {sorted(drifted)}")


_assert_registry_matches_schema()
