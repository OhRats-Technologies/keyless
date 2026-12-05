"""Configuration schema, OS paths, and migrations.

This package depends only on itself, so every layer above it can import it
without creating a cycle.
"""

from keyless.config.migrations import MigrationReport, ensure_migrated
from keyless.config.paths import AppPaths, current_paths, default_paths
from keyless.config.schema import (
    CACHE_DIR,
    CONFIG_DIR,
    DEFAULT_CAM1_ID,
    DEFAULT_CAM2_ID,
    DEFAULT_CONFIG_PATH,
    DEFAULT_LANDMARKER_MODEL_PATH,
    FACE_LANDMARKER_URL,
    AppConfig,
    ConfigValidationError,
)

__all__ = [
    "CACHE_DIR",
    "CONFIG_DIR",
    "DEFAULT_CAM1_ID",
    "DEFAULT_CAM2_ID",
    "DEFAULT_CONFIG_PATH",
    "DEFAULT_LANDMARKER_MODEL_PATH",
    "FACE_LANDMARKER_URL",
    "AppConfig",
    "AppPaths",
    "ConfigValidationError",
    "MigrationReport",
    "current_paths",
    "default_paths",
    "ensure_migrated",
]
