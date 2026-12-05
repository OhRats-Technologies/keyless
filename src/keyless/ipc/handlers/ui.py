"""UI resource handlers: the schema-v1 document and its action registry."""

from __future__ import annotations

from dataclasses import asdict
from typing import TYPE_CHECKING

from keyless.config.schema import AppConfig
from keyless.config.specs import SETTING_SPECS
from keyless.ipc.handlers.config import apply_config_patch
from keyless.ipc.handlers.permissions import request_permission
from keyless.ipc.handlers.setup import apply_setup_action, setup_snapshot
from keyless.ipc.http import ActionRejected, PatchRejected, Request
from keyless.ipc.outcomes import Outcome, response

if TYPE_CHECKING:
    from keyless.ipc.control import ControlServer


def ui_state(server: "ControlServer") -> dict[str, object] | None:
    """Build the schema-v1 UI document, or ``None`` when the engine is not wired."""
    builder = server.ui_contract_builder
    if builder is None:
        return None
    collect_doctor = server.doctor
    if collect_doctor is None:
        return None
    from keyless.platform.capabilities import detect_capabilities

    status = server.controller.status
    return builder(
        capabilities=detect_capabilities(paths=server.paths).as_dict(),
        doctor=collect_doctor(),
        config=asdict(AppConfig.load(server.paths.settings_path)),
        history=server.history.recent(10),
        model=server.model_service.snapshot(),
        setup=setup_snapshot(server),
        status={"state": status.state.value, "detail": status.detail},
        specs=[spec.as_dict() for spec in SETTING_SPECS],
    )


def get_ui_state(request: Request) -> dict[str, object]:
    document = ui_state(request.server)
    if document is None:
        return response(
            Outcome.ENGINE_NOT_RUNNING,
            detail="The engine is not running in this process.",
            document=None,
        )
    return document


def run_ui_action(server: "ControlServer", payload: dict[str, object]) -> object:
    """Default engine-side action registry for ``POST /v1/ui/action``."""
    action = str(payload.get("action") or "")
    arg = payload.get("arg")
    if action in ("start", "pause"):
        status = getattr(server.controller, action)()
        return {"state": status.state.value, "detail": status.detail}
    if action == "set_config":
        if not isinstance(arg, dict):
            raise ActionRejected("set_config requires an 'arg' object")
        try:
            return apply_config_patch(server.paths, arg)
        except PatchRejected as exc:
            raise ActionRejected("invalid config patch", errors=exc.errors) from exc
    if action == "setup":
        if not isinstance(arg, dict):
            raise ActionRejected("setup requires an 'arg' object")
        setup_action = str(arg.get("action") or "")
        if not setup_action:
            raise ActionRejected("setup 'arg' requires an action")
        raw_step = arg.get("step")
        step = raw_step if isinstance(raw_step, str) else None
        try:
            return apply_setup_action(server, setup_action, step)
        except ValueError as exc:
            raise ActionRejected(str(exc)) from exc
    if action == "select_camera":
        if not isinstance(arg, dict):
            raise ActionRejected("select_camera requires an 'arg' object")
        allowed = {"camera_mode", "cam1_by_id", "cam2_by_id"}
        unknown = sorted(set(arg) - allowed)
        if unknown:
            raise ActionRejected(
                "select_camera accepts camera_mode, cam1_by_id, cam2_by_id",
                errors={key: "unknown setting" for key in unknown},
            )
        try:
            return apply_config_patch(server.paths, arg)
        except PatchRejected as exc:
            raise ActionRejected("invalid config patch", errors=exc.errors) from exc
    if action == "allow":
        if not isinstance(arg, dict):
            raise ActionRejected("allow requires an 'arg' object")
        permission_id = str(arg.get("permission") or "")
        if not permission_id:
            raise ActionRejected("allow 'arg' requires a permission id")
        try:
            return request_permission(server.paths, permission_id)
        except ValueError as exc:
            raise ActionRejected(str(exc)) from exc
    if action == "models_download":
        return server.model_service.start_download()
    if action == "models_cancel":
        return server.model_service.cancel_download()
    if action == "diagnostics":
        collect_doctor = server.doctor
        if collect_doctor is None:
            return response(
                Outcome.ENGINE_NOT_RUNNING,
                detail="Diagnostics are not available in this process.",
                sections=[],
            )
        return collect_doctor()
    raise ActionRejected(f"unknown action {action!r}")


def post_ui_action(request: Request) -> dict[str, object]:
    payload = request.body()
    result = run_ui_action(request.server, payload)
    return {
        "ok": True,
        "action": str(payload.get("action") or ""),
        "result": result,
    }
