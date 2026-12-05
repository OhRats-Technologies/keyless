"""Recorded sessions: listing, recall summary, curation edits, blob reads, export."""

from __future__ import annotations

from pathlib import Path
from typing import Any


class SessionsMixin:
    def list_sessions(self) -> dict[str, Any]:
        from keyless.gaze.curate import list_session_summaries

        summaries = list_session_summaries(self.sessions_dir)
        return {
            "sessions_dir": str(self.sessions_dir),
            "sessions": [
                {
                    "session_id": s.session_id,
                    "started_ts_ns": s.started_ts_ns,
                    "event_count": s.event_count,
                    "click_count": s.click_count,
                    "covered_clicks": s.covered_clicks,
                    "accepted_clicks": s.accepted_clicks,
                    "rejected_clicks": s.rejected_clicks,
                    "recall": s.recall,
                    "apps": list(s.apps),
                    "has_screenshots": s.has_screenshots,
                    "redact_text": s.redact_text,
                    "dropped": s.dropped,
                }
                for s in summaries
            ],
        }

    def recall_summary(self) -> dict[str, Any]:
        from keyless.gaze.curate import evaluate_recall_summary

        summary = evaluate_recall_summary(self.sessions_dir)
        return {
            "sessions": summary.sessions,
            "clicks": summary.clicks,
            "hits": summary.hits,
            "overall_recall": summary.overall_recall,
            "gate_met": summary.gate_met,
            "per_app": [
                {
                    "app": row.app,
                    "clicks": row.clicks,
                    "hits": row.hits,
                    "recall": row.recall,
                }
                for row in summary.per_app
            ],
        }

    def _safe_session_dir(self, session_id: str) -> Path:
        root = self.sessions_dir.resolve()
        target = (root / session_id).resolve()
        if target == root or root not in target.parents:
            raise ValueError("invalid session id")
        if not target.exists():
            raise FileNotFoundError(f"session {session_id!r} not found")
        return target

    def get_session(self, session_id: str) -> dict[str, Any]:
        from keyless.gaze.metrics import metric_table
        from keyless.gaze.replay import load_session

        sdir = self._safe_session_dir(session_id)
        session = load_session(sdir)
        return {
            "session_id": session.session_id,
            "meta": session.meta,
            "events": session.events,
            "metrics": metric_table(session.events),
        }

    def patch_event(
        self, session_id: str, index: int, payload: dict[str, Any]
    ) -> dict[str, Any]:
        from keyless.gaze.curate import update_event

        sdir = self._safe_session_dir(session_id)
        kwargs: dict[str, Any] = {}
        if "accepted" in payload:
            kwargs["accepted"] = payload["accepted"]
        if "target" in payload:
            kwargs["target"] = payload["target"]
        updated = update_event(sdir, index, **kwargs)
        return {"event": updated, "index": index}

    def remove_event(self, session_id: str, index: int) -> dict[str, Any]:
        from keyless.gaze.curate import delete_event

        sdir = self._safe_session_dir(session_id)
        remaining = delete_event(sdir, index)
        return {"remaining": remaining}

    def remove_session(self, session_id: str) -> dict[str, Any]:
        from keyless.gaze.curate import delete_session

        sdir = self._safe_session_dir(session_id)
        delete_session(self.sessions_dir, sdir)
        return {"deleted": session_id}

    def read_blob(self, session_id: str, filename: str) -> bytes:
        sdir = self._safe_session_dir(session_id)
        blobs_root = (sdir / "blobs").resolve()
        target = (blobs_root / filename).resolve()
        if blobs_root not in target.parents or not target.exists():
            raise FileNotFoundError(filename)
        return target.read_bytes()

    def create_sample_session(self) -> dict[str, Any]:
        from keyless.gaze.curate import seed_demo_session

        sdir = seed_demo_session(self.paths)
        return {"session_id": sdir.name}

    def export_split(self, *, out_dir: str | None = None, seed: int = 42) -> dict[str, Any]:
        from keyless.gaze.curate import export_curated_split

        target = Path(out_dir) if out_dir else (self.paths.data_dir / "exports" / "curated-split")
        manifest = export_curated_split(self.sessions_dir, target, seed=seed)
        return {"out_dir": str(target), "manifest": manifest}
