"""Schema-v1 UI contract: the engine-owned screen document the web UI renders.

Pure Python, no I/O. ``build_ui_state`` takes plain dictionaries that the
control plane already has and returns one JSON-serialisable document.

Rows are a closed set (:data:`ROW_KINDS`); screens are Home, Activity, Settings
and Setup. Rows are capability-gated: a row exists only when the matching
``CapabilityReport`` entry is available or degraded, so missing features are
omitted rather than rendered as disabled imitations.

The screen document lives here; the action registry lives in the engine
(``keyless.ipc.control``), which injects ``build_ui_state`` as its
``ui_contract_builder``.
"""

from __future__ import annotations

from keyless.core.ui_contract.document import ROW_KINDS, SCHEMA_VERSION, build_ui_state
from keyless.core.ui_contract.rows import (
    ActionRow,
    PermissionRow,
    PickerRow,
    ProgressRow,
    Row,
    Screen,
    Section,
    StatusRow,
    TextRow,
)

__all__ = [
    "ROW_KINDS",
    "SCHEMA_VERSION",
    "ActionRow",
    "PermissionRow",
    "PickerRow",
    "ProgressRow",
    "Row",
    "Screen",
    "Section",
    "StatusRow",
    "TextRow",
    "build_ui_state",
]
