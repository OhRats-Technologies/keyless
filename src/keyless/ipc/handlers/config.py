"""Config resource handlers: read, schema and validated partial updates."""

from __future__ import annotations

from dataclasses import asdict

from keyless.config.paths import AppPaths
from keyless.config.schema import AppConfig
from keyless.config.specs import SETTING_SPECS, spec_for, validate_patch
from keyless.ipc.http import PatchRejected, Request


def config_document(paths: AppPaths) -> dict[str, object]:
    return asdict(AppConfig.load(paths.settings_path))


def apply_config_patch(
    paths: AppPaths, patch: dict[str, object]
) -> dict[str, object]:
    """Validate and persist one partial config update."""
    errors = validate_patch(patch)
    if errors:
        raise PatchRejected(errors)
    cfg = AppConfig.load(paths.settings_path)
    changed = [key for key, value in patch.items() if getattr(cfg, key) != value]
    for key in changed:
        setattr(cfg, key, patch[key])
    if changed:
        cfg.save(paths.settings_path)
    restart_required = any(
        (spec := spec_for(key)) is not None and spec.apply == "restart"
        for key in changed
    )
    return {
        "config": asdict(cfg),
        "restart_required": restart_required,
        "changed": changed,
    }


def get_config(request: Request) -> dict[str, object]:
    return config_document(request.server.paths)


def get_schema(_request: Request) -> dict[str, object]:
    from keyless.platform.router import current_host

    return {
        "schema_version": 1,
        "host": current_host(),
        "settings": [spec.as_dict() for spec in SETTING_SPECS],
    }


def post_config(request: Request) -> dict[str, object]:
    return apply_config_patch(request.server.paths, request.body())
