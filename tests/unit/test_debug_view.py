"""Unit tests for the live Agent Output Debug endpoints and reasoning/tool tap capture."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from keyless.config.paths import AppPaths
from keyless.ipc.handlers.debug import _DEBUG_LOG, build_agent_debug_snapshot
from keyless.ipc.transcript import assistant_path_for, write_assistant_state, write_transcript
from keyless.models.reasoning import TAP, TOOLS, ToolCall


class _FakeHistory:
    def recent(self, limit: int = 50) -> list[dict[str, object]]:
        return [
            {
                "id": 1,
                "timestamp": "2026-12-22T22:55:00Z",
                "transcript": "click deploy",
                "route": "water",
                "action": "click",
                "ok": True,
                "latency_ms": 142,
            }
        ][:limit]


def test_agent_debug_snapshot_captures_reasoning_tools_and_assistant(tmp_path: Path) -> None:
    paths = AppPaths(
        config_dir=tmp_path / "cfg",
        data_dir=tmp_path / "data",
        cache_dir=tmp_path / "cache",
        logs_dir=tmp_path / "logs",
    )
    paths.config_dir.mkdir(parents=True)
    paths.data_dir.mkdir(parents=True)

    _DEBUG_LOG.clear()
    _DEBUG_LOG.ensure_subscribed()

    stream = TAP.open("OhRats/Qwen3.5-9B-Water")
    stream.update("Locating the Deploy button in the top toolbar.")
    stream.close()

    TOOLS.emit(
        ToolCall(
            n=1,
            tool="click",
            target="Deploy",
            outcome="clicked (640, 120)",
            ok=True,
            thought="Found Deploy via AX tree.",
            model="OhRats/Qwen3.5-9B-Water",
            think_s=0.11,
            run_s=0.02,
        )
    )

    write_transcript(paths.transcript_path, "click deploy", final=True)
    write_assistant_state(
        assistant_path_for(paths.transcript_path),
        phase="done",
        transcript="click deploy",
        reasoning="Found Deploy in the top toolbar.",
        response="Clicked Deploy.",
        action="click",
        target="Deploy",
        coords=(640, 120),
        model="OhRats/Qwen3.5-9B-Water",
    )

    fake_server = SimpleNamespace(
        paths=paths,
        controller=SimpleNamespace(
            status=SimpleNamespace(state=SimpleNamespace(value="listening"), detail="Listening")
        ),
        history=_FakeHistory(),
    )

    snap = build_agent_debug_snapshot(fake_server, limit=50)
    assert snap["assistant"]["model"] == "OhRats/Qwen3.5-9B-Water"
    assert snap["assistant"]["reasoning"] == "Found Deploy in the top toolbar."
    assert snap["transcript"]["text"] == "click deploy"
    kinds = {ev["kind"] for ev in snap["events"]}
    assert {"thought", "tool"} <= kinds
    assert len(snap["actions"]) == 1

    _DEBUG_LOG.clear()
    snap_after = build_agent_debug_snapshot(fake_server, limit=50)
    assert snap_after["events"] == []
