"""The Home screen: engine status, readiness, the one primary CTA, devices."""

from __future__ import annotations

from typing import Any

from keyless.core.ui_contract.capabilities import (
    available,
    cap_detail,
    cap_status,
    permission_rows,
    status_row,
)
from keyless.core.ui_contract.rows import (
    ActionRow,
    PickerRow,
    ProgressRow,
    Row,
    Section,
    StatusRow,
    TextRow,
)

_ENGINE_STATES = {
    "listening": ("Listening", "ok"),
    "paused": ("Paused", "idle"),
    "error": ("Needs attention", "bad"),
    "stopped": ("Ready", "idle"),
}


def primary_action(state: str) -> ActionRow:
    if state == "listening":
        return ActionRow(title="Pause", action="pause", style="primary", enabled=True)
    if state == "paused":
        return ActionRow(title="Resume", action="start", style="primary", enabled=True)
    if state == "error":
        return ActionRow(title="Try again", action="start", style="primary", enabled=True)
    return ActionRow(title="Start listening", action="start", style="primary", enabled=True)


def spec_by_key(specs: list[dict[str, Any]], key: str) -> dict[str, Any] | None:
    for spec in specs:
        if isinstance(spec, dict) and spec.get("key") == key:
            return spec
    return None


def camera_options(doctor: dict[str, Any]) -> tuple[dict[str, Any], ...]:
    cameras = doctor.get("cameras")
    if not isinstance(cameras, dict):
        return ()
    discovered = cameras.get("discovered")
    if not isinstance(discovered, list):
        return ()
    options: list[dict[str, Any]] = []
    for camera in discovered:
        if not isinstance(camera, dict):
            continue
        value = camera.get("path") or camera.get("id")
        label = camera.get("name") or camera.get("path") or camera.get("id")
        if value and label:
            options.append({"label": str(label), "value": str(value)})
    return tuple(options)


def audio_options(doctor: dict[str, Any]) -> tuple[dict[str, Any], ...]:
    audio = doctor.get("audio")
    if not isinstance(audio, dict):
        return ()
    inputs = audio.get("inputs")
    if not isinstance(inputs, list):
        return ()
    options: list[dict[str, Any]] = []
    for device in inputs:
        if not isinstance(device, dict):
            continue
        name = str(device.get("name") or "").strip()
        if name:
            options.append({"label": name, "value": name})
    return tuple(options)


def _readiness(capabilities: dict[str, Any], model: dict[str, Any]) -> list[Row]:
    rows: list[Row] = []
    camera_row = status_row("Camera", cap_status(capabilities, "cameras"), cap_detail(capabilities, "cameras"))
    if camera_row is not None:
        rows.append(camera_row)
    audio_row = status_row("Microphone", cap_status(capabilities, "audio"), cap_detail(capabilities, "audio"))
    if audio_row is not None:
        rows.append(audio_row)
    if available(capabilities, "stt") and model:
        ready = bool(model.get("ready"))
        label = str(model.get("display_name") or model.get("name") or "Speech model")
        rows.append(
            StatusRow(
                title=label,
                state="ok" if ready else "warn",
                detail="Ready offline" if ready else "Download in Setup",
            )
        )
    permissions = permission_rows(capabilities)
    if permissions:
        states = [row.state for row in permissions]
        if any(item in ("denied", "needs_restart") for item in states):
            rows.append(
                StatusRow(
                    title="Permissions",
                    state="warn",
                    detail="Some permissions need attention in Setup.",
                )
            )
        elif all(item == "granted" for item in states):
            rows.append(StatusRow(title="Permissions", state="ok", detail="All granted."))
    return rows


def _pickers(
    capabilities: dict[str, Any],
    doctor: dict[str, Any],
    config: dict[str, Any],
    specs: list[dict[str, Any]],
) -> list[Row]:
    rows: list[Row] = []
    if available(capabilities, "cameras"):
        options = camera_options(doctor)
        if options:
            rows.append(
                PickerRow(
                    title="Camera",
                    options=options,
                    selected=config.get("cam1_by_id"),
                    action="select_camera",
                    key="cam1_by_id",
                )
            )
    if available(capabilities, "audio"):
        inputs = audio_options(doctor)
        if inputs:
            rows.append(
                PickerRow(
                    title="Microphone",
                    options=({"label": "System default", "value": None},) + inputs,
                    selected=config.get("audio_device"),
                    action="set_config",
                    key="audio_device",
                )
            )
    if available(capabilities, "llm_provider"):
        provider_spec = spec_by_key(specs, "llm_provider")
        if provider_spec is not None:
            rows.append(
                PickerRow(
                    title=str(provider_spec.get("label") or "Provider"),
                    options=tuple(
                        {"label": str(option), "value": str(option)}
                        for option in provider_spec.get("options") or ()
                    ),
                    selected=config.get("llm_provider"),
                    action="set_config",
                    key="llm_provider",
                )
            )
    return rows


def _recent(history: list[dict[str, Any]]) -> list[Row]:
    rows: list[Row] = []
    for item in history[:3]:
        if not isinstance(item, dict):
            continue
        heard = str(item.get("transcript") or "").strip()
        outcome = str(item.get("target") or item.get("result") or item.get("route") or "").strip()
        rows.append(TextRow(title=heard or "Action", detail=outcome))
    return rows


def home_sections(
    *,
    capabilities: dict[str, Any],
    doctor: dict[str, Any],
    config: dict[str, Any],
    history: list[dict[str, Any]],
    model: dict[str, Any],
    status: dict[str, Any],
    specs: list[dict[str, Any]],
) -> list[Section]:
    state = str(status.get("state", "stopped"))
    detail = str(status.get("detail", ""))
    engine_title, engine_state = _ENGINE_STATES.get(state, ("Ready", "idle"))

    sections: list[Section] = [
        Section(
            "Status",
            (StatusRow(title=f"Engine: {engine_title}", state=engine_state, detail=detail),),
        )
    ]

    readiness = _readiness(capabilities, model)
    if readiness:
        sections.append(Section("Readiness", tuple(readiness)))

    sections.append(Section("Action", (primary_action(state),)))

    job = model.get("job") if isinstance(model, dict) else None
    if isinstance(job, dict) and str(job.get("state", "")) in ("downloading", "verifying"):
        percent = float(job.get("percent") or 0.0)
        sections.append(
            Section(
                "Download",
                (
                    ProgressRow(
                        title="Downloading speech model",
                        fraction=round(percent / 100.0, 3) if percent > 0 else None,
                        indeterminate=percent <= 0,
                    ),
                ),
            )
        )

    pickers = _pickers(capabilities, doctor, config, specs)
    if pickers:
        sections.append(Section("Devices and provider", tuple(pickers)))

    recent = _recent(history)
    if recent:
        sections.append(Section("Recent", tuple(recent)))
    return sections
