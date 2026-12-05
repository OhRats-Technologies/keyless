"""Local action history (SQLite) for the history surface."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from keyless.config.paths import AppPaths, current_paths

SCHEMA = """
CREATE TABLE IF NOT EXISTS actions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    transcript TEXT NOT NULL DEFAULT '',
    route TEXT NOT NULL DEFAULT '',
    target TEXT NOT NULL DEFAULT '',
    result TEXT NOT NULL DEFAULT '',
    latency_ms REAL NOT NULL DEFAULT 0,
    tier TEXT NOT NULL DEFAULT '',
    app TEXT NOT NULL DEFAULT '',
    success INTEGER NOT NULL DEFAULT 1,
    details TEXT NOT NULL DEFAULT ''
);
CREATE INDEX IF NOT EXISTS actions_created_at ON actions(created_at DESC);
"""


@dataclass(frozen=True)
class ActionRecord:
    transcript: str
    route: str = ""
    target: str = ""
    result: str = ""
    latency_ms: float = 0.0
    tier: str = ""
    app: str = ""
    success: bool = True
    created_at: str = ""
    details: dict[str, Any] | None = None


def _parse_details(raw: object) -> dict[str, Any]:
    if not raw or not isinstance(raw, str):
        return {}
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else {}
    except (ValueError, TypeError):
        return {}


class HistoryStore:
    """Retention is user-configurable later; the schema stays small."""

    def __init__(self, paths: AppPaths | None = None, db_path: Path | None = None) -> None:
        self.paths = paths or current_paths()
        self.db_path = db_path or self.paths.history_db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as conn:
            conn.executescript(SCHEMA)
            cols = {row["name"] for row in conn.execute("PRAGMA table_info(actions)").fetchall()}
            if "details" not in cols:
                conn.execute("ALTER TABLE actions ADD COLUMN details TEXT NOT NULL DEFAULT ''")

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=5.0)
        conn.row_factory = sqlite3.Row
        return conn

    def add(self, record: ActionRecord) -> int:
        created = record.created_at or datetime.now(timezone.utc).isoformat()
        details_json = json.dumps(record.details, default=str) if record.details else ""
        with self._connect() as conn:
            cursor = conn.execute(
                """
                INSERT INTO actions
                    (created_at, transcript, route, target, result, latency_ms, tier, app, success, details)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    created,
                    record.transcript,
                    record.route,
                    record.target,
                    record.result,
                    float(record.latency_ms),
                    record.tier,
                    record.app,
                    1 if record.success else 0,
                    details_json,
                ),
            )
            return int(cursor.lastrowid)

    def merge_details(self, row_id: int, patch: dict[str, Any]) -> None:
        """Add keys to a row's details; used when work finishes after the row was written."""
        with self._connect() as conn:
            row = conn.execute("SELECT details FROM actions WHERE id = ?", (row_id,)).fetchone()
            if row is None:
                return
            merged = {**_parse_details(row["details"]), **patch}
            conn.execute(
                "UPDATE actions SET details = ? WHERE id = ?",
                (json.dumps(merged, default=str), row_id),
            )

    def recent(self, limit: int = 100) -> list[dict[str, object]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM actions ORDER BY id DESC LIMIT ?", (max(1, int(limit)),)
            ).fetchall()
        return [
            {
                "id": row["id"],
                "created_at": row["created_at"],
                "transcript": row["transcript"],
                "route": row["route"],
                "target": row["target"],
                "result": row["result"],
                "latency_ms": row["latency_ms"],
                "tier": row["tier"],
                "app": row["app"],
                "success": bool(row["success"]),
                "details": _parse_details(row["details"]) if "details" in row.keys() else {},
            }
            for row in rows
        ]

    def clear(self) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM actions")
