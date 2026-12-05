"""End-to-end integration check of the full macOS voice assistant stack.

Exercises live:
  MacOSDesktopAccessibilityBridge + D1SystemOneClient (d1-2B)
  + MlxVlmProvider (LFM3-VL-2B) + TargetingService + VoiceCommandRouter
  + VoiceDispatcher + HistoryStore + NativeAssistantHud state (assistant.json).

Uses DryRunPointerBackend so no real mouse clicks or keystrokes are injected.
"""

from __future__ import annotations

import json
import sys
import tempfile
import time
from pathlib import Path

from rich.console import Console

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keyless.config.schema import AppConfig
from keyless.core.history import HistoryStore
from keyless.daemon.voice import VoiceDispatcher
from keyless.input.pointer import DryRunPointerBackend
from keyless.models.d1_system1 import D1SystemOneClient
from keyless.models.providers.selection import resolve_text_role
from keyless.platform.macos.accessibility import MacOSDesktopAccessibilityBridge
from keyless.platform.macos.assistant_hud import compute_hud_state
from keyless.platform.router import get_display_layout
from keyless.routing.dispatcher import VoiceCommandRouter
from keyless.routing.llm import LLMAgent
from keyless.targeting import LlmGrounding, TargetingService
from keyless.vision.ui_detector import GazeUIDetector


def main() -> int:
    cfg = AppConfig.load()
    layout = get_display_layout()
    ax = MacOSDesktopAccessibilityBridge()
    assert ax.available, "macOS Accessibility bridge is not available"

    d1 = D1SystemOneClient()
    d1.warm_async()
    for _ in range(120):
        if d1.available:
            break
        time.sleep(0.25)
    assert d1.available, "d1-2B System-1 worker did not become ready"

    text_role = resolve_text_role(cfg)
    assert type(text_role.provider).__name__ == "MlxVlmProvider", (
        f"Expected MlxVlmProvider, got {type(text_role.provider).__name__}"
    )

    clicks_seen: list[tuple[int, int]] = []
    pointer = DryRunPointerBackend(layout.total_width, layout.total_height)
    targeting = TargetingService(
        detector=GazeUIDetector(),
        dom_bridge=None,
        desktop_atspi=ax,
        layout=layout,
        llm=LlmGrounding(model_name=cfg.gaze_vlm_model, system1=d1),
    )
    llm = LLMAgent(text_role.provider)
    router = VoiceCommandRouter(
        pointer=pointer,
        llm_agent=llm,
        targeting=targeting,
        on_before_click=lambda x, y: clicks_seen.append((x, y)),
        system1=d1,
    )

    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        history = HistoryStore(db_path=tmp / "history.db")
        assistant_path = tmp / "assistant.json"
        dispatcher = VoiceDispatcher(
            router,
            console=Console(quiet=True),
            pointer=pointer,
            history=history,
            assistant_path=assistant_path,
        )

        # 1. Casual chatter -> ignored by d1-2B, not logged, HUD idle
        t0 = time.perf_counter()
        r1 = dispatcher.handle("Hey did you grab coffee earlier?")
        dt1 = (time.perf_counter() - t0) * 1000.0
        assert r1 is not None and r1.route == "ignored", f"Chatter not ignored: {r1}"
        assert history.recent(10) == [], "Ignored chatter should not be logged to Activity"
        assert compute_hud_state(tmp).visible is False, "HUD should stay hidden on ignored chatter"

        # 2. Deterministic command -> logged + HUD Action
        t0 = time.perf_counter()
        r2 = dispatcher.handle("Scroll down")
        dt2 = (time.perf_counter() - t0) * 1000.0
        assert r2 is not None and r2.route == "deterministic"
        hud2 = compute_hud_state(tmp)
        assert hud2.visible and hud2.badge == "Action"

        # 3. Live macOS AX click on a real element in the frontmost window
        nodes = [n for n in ax.scan_active_window(max_nodes=60) if n.name and len(n.name.strip()) >= 3]
        assert nodes, "No labeled AX nodes found in frontmost window"
        target_label = nodes[0].name.strip()
        t0 = time.perf_counter()
        r3 = dispatcher.handle(f"Click on {target_label}")
        dt3 = (time.perf_counter() - t0) * 1000.0
        assert r3 is not None and r3.route == "gaze_vlm_click", f"AX click failed: {r3}"
        assert len(clicks_seen) >= 1, "on_before_click (CUA cursor hook) did not fire"
        hud3 = compute_hud_state(tmp)
        assert hud3.visible and hud3.badge == "Action"

        # 4. Screenshot-aware System-2 Ask via native MlxVlmProvider
        t0 = time.perf_counter()
        r4 = dispatcher.handle("Ask what is 2 plus 2?")
        dt4 = (time.perf_counter() - t0) * 1000.0
        assert r4 is not None and r4.route == "assistant", f"Ask failed: {r4}"
        hud4 = compute_hud_state(tmp)
        assert hud4.visible and hud4.badge == "Assistant" and hud4.response

        recent = history.recent(10)
        assert len(recent) == 3, f"Expected 3 logged actions, got {len(recent)}"

        summary = {
            "chatter_ignored": {"route": r1.route, "ms": round(dt1, 1)},
            "scroll_direct": {"route": r2.route, "ms": round(dt2, 1)},
            "live_ax_click": {
                "target": target_label,
                "route": r3.route,
                "detail": r3.detail,
                "cua_hook_xy": clicks_seen[-1],
                "ms": round(dt3, 1),
            },
            "system2_ask": {
                "route": r4.route,
                "reply": r4.detail[:120],
                "via": (r4.payload or {}).get("via"),
                "ms": round(dt4, 1),
            },
            "history_rows": len(recent),
        }
        print(json.dumps(summary, indent=2))

    llm.close()
    targeting.close()
    d1.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
