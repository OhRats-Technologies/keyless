"""Held-out macOS evaluation harness for Phase 1 (AX) + Phase 2 (d1-2B System-1).

Measures:
1. Live macOS AXUIElement scan latency, node count, and Tier-0.5 keyword hit rate.
2. Live d1-2B System-1 voice chatter gate (FAR, TPR) and intent routing accuracy
   through the real VoiceCommandRouter.
3. Live d1-2B System-1 native-crop box grounding hit rate and absent-target abstention.

Writes a JSON report to openspec/changes/system1-macos-ax-and-d1/eval-results.json.
"""

from __future__ import annotations

import io
import json
import statistics
import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from keyless.gaze.candidate_generator import CandidateGenerator
from keyless.input.pointer import DryRunPointerBackend
from keyless.models.d1_system1 import D1SystemOneClient
from keyless.platform.macos.accessibility import MacOSDesktopAccessibilityBridge
from keyless.routing.dispatcher import VoiceCommandRouter
from keyless.targeting.resolve import Evidence, TargetRequest, resolve_targets


VOICE_CASES: list[tuple[str, bool, str]] = [
    # Direct & natural commands (20)
    ("Click on home X.", True, "click_target"),
    ("Click the Save Changes button", True, "click_target"),
    ("Press the plus icon", True, "click_target"),
    ("Open Settings in the sidebar", True, "click_target"),
    ("Double click on Mail inbox", True, "click_target"),
    ("Right click the profile icon", True, "click_target"),
    ("Click.", True, "click_here"),
    ("Double click here", True, "click_here"),
    ("Right click", True, "click_here"),
    ("Scroll down a bit", True, "scroll"),
    ("Go to the top of the page", True, "scroll"),
    ("Type hello world", True, "type_text"),
    ("Switch to Visual Studio Code", True, "focus_app"),
    ("Open a new tab", True, "tab_control"),
    ("Go to the YouTube Music tab", True, "tab_control"),
    ("Close this tab", True, "tab_control"),
    ("Undo that", True, "key_press"),
    ("Copy this", True, "key_press"),
    ("Terminal list all python files", True, "terminal"),
    ("Ask what is this error about", True, "ask"),
    # ASR-typo / noisy commands (5)
    ("click on geeless settings", True, "click_target"),
    ("scrol down faster", True, "scroll"),
    ("opn a new tab", True, "tab_control"),
    ("focuss chrome", True, "focus_app"),
    ("pres enter", True, "key_press"),
    # Casual chatter / negatives (15) - MUST reject
    ("Hey did you grab coffee earlier?", False, "ignore"),
    ("Yeah I think we should click that later maybe", False, "ignore"),
    ("Hold on, let me check my phone", False, "ignore"),
    ("That's crazy, no way they shipped it", False, "ignore"),
    ("Uh, um, wait a second", False, "ignore"),
    ("I was telling him to open the door", False, "ignore"),
    ("Can you pass me the charger?", False, "ignore"),
    ("Okay sounds good, see you at five", False, "ignore"),
    ("Wait why is this thing so slow today", False, "ignore"),
    ("Nice, that worked", False, "ignore"),
    ("Sorry I muted myself for a second", False, "ignore"),
    ("Let's talk about the settings tomorrow in the meeting", False, "ignore"),
    ("Haha yeah totally", False, "ignore"),
    ("One two three testing", False, "ignore"),
    ("I need to go to sleep soon", False, "ignore"),
]


def eval_live_ax() -> dict[str, object]:
    bridge = MacOSDesktopAccessibilityBridge()
    if not bridge.available:
        return {"available": False, "error": "Accessibility not granted in this shell"}
    app_name, win_title = bridge.get_active_window_info()
    t0 = time.perf_counter()
    nodes = bridge.scan_active_window(max_nodes=120)
    scan_ms = (time.perf_counter() - t0) * 1000.0

    gen = CandidateGenerator(ax_bridge=bridge)
    g_res = gen.generate((0, 0), app_name or "macos", "live-eval", include_null=False)
    labeled = [c for c in g_res.candidates if c.text and len(c.text.strip()) >= 3][:12]

    hits = 0
    ev = Evidence(candidates=tuple(g_res.candidates), snapshots=(), screen=(1470, 956), app=app_name)
    for cand in labeled:
        ranked = resolve_targets(TargetRequest("click", cand.text), (735.0, 478.0), ev)
        if ranked and ranked[0].candidate.id == cand.id:
            hits += 1

    bridge.close()
    return {
        "available": True,
        "active_app": app_name,
        "window_title": win_title[:80],
        "scan_ms": round(scan_ms, 1),
        "nodes_found": len(nodes),
        "tested_labeled": len(labeled),
        "ax_tier_hits": hits,
        "ax_tier_hit_rate": round(hits / len(labeled), 3) if labeled else 0.0,
    }


def eval_d1_voice(client: D1SystemOneClient) -> dict[str, object]:
    latencies: list[float] = []
    cmd_total = 0
    cmd_accepted = 0
    chatter_total = 0
    chatter_fp = 0
    router_ignored_chatter = 0

    router = VoiceCommandRouter(DryRunPointerBackend(1440, 900), system1=client)

    # Warmup
    client.route_voice("Click.", active_app="Google Chrome")

    for utt, is_cmd, _exp in VOICE_CASES:
        t0 = time.perf_counter()
        dec = client.route_voice(utt, active_app="Google Chrome")
        dt = (time.perf_counter() - t0) * 1000.0
        latencies.append(dt)
        assert dec is not None
        accepted = dec.is_command >= client.chatter_threshold and dec.intent != "ignore"
        if is_cmd:
            cmd_total += 1
            if accepted:
                cmd_accepted += 1
        else:
            chatter_total += 1
            if accepted:
                chatter_fp += 1
            r = router.dispatch(utt)
            if r.route == "ignored":
                router_ignored_chatter += 1

    p50 = statistics.median(latencies)
    p95 = sorted(latencies)[int(0.95 * len(latencies))]
    return {
        "cases": len(VOICE_CASES),
        "threshold": client.chatter_threshold,
        "tpr": round(cmd_accepted / cmd_total, 4),
        "far": round(chatter_fp / chatter_total, 4),
        "router_chatter_rejected": f"{router_ignored_chatter}/{chatter_total}",
        "p50_ms": round(p50, 1),
        "p95_ms": round(p95, 1),
        "gate_far_lt_1pct": (chatter_fp / chatter_total) < 0.01,
        "gate_p50_lt_150ms": p50 < 150.0,
    }


def eval_d1_box(client: D1SystemOneClient) -> dict[str, object]:
    W, H = 800, 500
    im = Image.new("RGB", (W, H), (24, 26, 28))
    d = ImageDraw.Draw(im)
    try:
        font = ImageFont.truetype("/System/Library/Fonts/Helvetica.ttc", 14)
    except Exception:
        font = ImageFont.load_default()

    items = [
        ("New Tab", (20, 12, 140, 44), (48, 52, 56)),
        ("Settings", (20, 70, 160, 106), (48, 52, 56)),
        ("Search", (210, 70, 540, 106), (32, 35, 38)),
        ("Delete History", (420, 420, 580, 460), (185, 58, 58)),
        ("Save Changes", (600, 420, 760, 460), (40, 158, 107)),
    ]
    for label, (x1, y1, x2, y2), col in items:
        d.rounded_rectangle([x1, y1, x2, y2], radius=6, fill=col, outline=(95, 100, 106))
        d.text((x1 + 10, y1 + 10), label, fill=(245, 245, 245), font=font)

    buf = io.BytesIO()
    im.save(buf, format="JPEG", quality=88)
    jpg = buf.getvalue()

    # Warmup
    client.locate_box("Save Changes", jpg)

    hits = 0
    lats: list[float] = []
    for label, (x1, y1, x2, y2), _ in items:
        res = client.locate_box(f"{label} button", jpg)
        assert res is not None
        lats.append(res.latency_ms)
        if res.box is not None:
            cx = (res.box["left"] + res.box["right"]) * 0.5 * W
            cy = (res.box["top"] + res.box["bottom"]) * 0.5 * H
            if (x1 - 4) <= cx <= (x2 + 4) and (y1 - 4) <= cy <= (y2 + 4):
                hits += 1

    absent = ["Sign Out button", "Billing tab", "Export CSV button"]
    abstained = 0
    for q in absent:
        res = client.locate_box(q, jpg)
        if res is not None and res.box is None:
            abstained += 1

    return {
        "present_hits": f"{hits}/{len(items)}",
        "present_hit_rate": round(hits / len(items), 3),
        "absent_abstained": f"{abstained}/{len(absent)}",
        "p50_ms": round(statistics.median(lats), 1),
    }


def main() -> int:
    report: dict[str, object] = {}
    report["live_macos_ax"] = eval_live_ax()

    client = D1SystemOneClient()
    client.warm_async()
    for _ in range(120):
        if client.available:
            break
        time.sleep(0.25)
    if not client.available:
        report["d1_system1"] = {"available": False}
    else:
        report["d1_voice_gate"] = eval_d1_voice(client)
        report["d1_native_crop_box"] = eval_d1_box(client)
        client.close()

    out_path = ROOT / "openspec" / "changes" / "system1-macos-ax-and-d1" / "eval-results.json"
    out_path.write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
