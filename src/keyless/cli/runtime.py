"""Map CLI overrides onto a loaded :class:`AppConfig`."""

from __future__ import annotations

from keyless.config import AppConfig


def apply_runtime_overrides(
    cfg: AppConfig,
    camera_backend: str | None = None,
    exp1: int | None = None,
    gain1: int | None = None,
    exp2: int | None = None,
    gain2: int | None = None,
    hotkey: str | None = None,
    stt_provider: str | None = None,
    llm_backend: str | None = None,
    llm_provider: str | None = None,
    llm_preset: str | None = None,
    llm_model: str | None = None,
    acp_agent: str | None = None,
    vlm_model: str | None = None,
    vlm_provider: str | None = None,
    action_backend: str | None = None,
    vlm_remote_consent: bool | None = None,
    no_vlm: bool = False,
    ptt: bool = False,
    pop_click: bool | None = None,
    eye_mouse: bool | None = None,
    firefox_port: int | None = None,
    no_firefox_bridge: bool = False,
    no_playwright_browser: bool = False,
    pop_peak: float | None = None,
    pop_rms: float | None = None,
) -> AppConfig:
    """Copy explicitly provided options onto ``cfg`` and return it."""
    for field, value in (
        ("cam1_exposure", exp1),
        ("cam1_gain", gain1),
        ("cam2_exposure", exp2),
        ("cam2_gain", gain2),
        ("ptt_hotkey", hotkey),
        ("stt_provider", stt_provider),
        ("llm_backend", llm_backend),
        ("llm_provider", llm_provider),
        ("llm_preset", llm_preset),
        ("llm_model", llm_model),
        ("acp_agent_id", acp_agent),
        ("gaze_vlm_model", vlm_model),
        ("gaze_vlm_provider", vlm_provider),
        ("gaze_vlm_remote_consent", vlm_remote_consent),
        ("enable_pop_click", pop_click),
        ("gaze_cursor_control", eye_mouse),
        ("firefox_bridge_port", firefox_port),
        ("pop_min_peak", pop_peak),
        ("pop_min_rms", pop_rms),
    ):
        if value is not None:
            setattr(cfg, field, value)
    if camera_backend in ("v4l2", "pipewire"):
        cfg.camera_backend = camera_backend
    if action_backend in ("native", "cua"):
        cfg.action_backend = action_backend
    if no_vlm:
        cfg.gaze_vlm_enabled = False
    if ptt:
        cfg.always_on_voice = False
    if no_firefox_bridge:
        cfg.firefox_bridge_enabled = False
    if no_playwright_browser:
        cfg.playwright_browser_enabled = False
    return cfg
