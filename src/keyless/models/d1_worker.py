"""Standalone JSON-over-stdio worker for LiquidAI d1-2B (System 1).

Runs inside an environment with ``mlx-vlm >= 0.8.0`` installed. Reads
newline-delimited JSON requests from stdin, writes newline-delimited JSON
responses to stdout, and exits immediately when stdin closes.
"""

from __future__ import annotations

import base64
import io
import json
import os
import sys
import time
from typing import Any

ROUTE_QUESTIONS: dict[str, dict[str, Any]] = {
    "is_command": {
        "type": "noul",
        "instructions": (
            "Is the speaker issuing a direct command or question to their computer "
            "assistant (not casual conversation with another person or thinking aloud)?"
        ),
    },
    "intent": {
        "type": "choice",
        "instructions": "Select the desktop action requested by the speaker.",
        "criteria": {
            "click_target": "Click, press, open, or select a named UI button, tab, link, or icon on screen",
            "click_here": "Click, double click, or right click at the current spot without naming a target",
            "scroll": "Scroll up, down, left, right, top, or bottom",
            "type_text": "Type or dictate literal text",
            "open_web": "Open a website, web service, or URL in the browser (e.g. YouTube, Gmail, GitHub, Reddit, Google)",
            "focus_app": "Switch to or open a native desktop application (e.g. Chrome, VS Code, Terminal, Finder, Slack)",
            "tab_control": "Open a new tab, close tab, or switch to a browser tab",
            "key_press": "Press a keyboard shortcut or key like enter, escape, copy, paste, undo",
            "terminal": "Run or generate a terminal shell command",
            "ask": "Ask the assistant a general or screen-related question",
            "ignore": "Casual speech, conversation with someone else, filler, or not aimed at the computer",
        },
    },
    "target": {
        "type": "text",
        "instructions": "The exact UI element name, app name, tab name, or literal text to type (if any).",
    },
}


def _emit(payload: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, separators=(",", ":")) + "\n")
    sys.stdout.flush()


def _load_image(req: dict[str, Any]):  # type: ignore[no-untyped-def]
    from PIL import Image

    if req.get("image_path"):
        return Image.open(str(req["image_path"])).convert("RGB")
    if req.get("image_b64"):
        raw = base64.b64decode(str(req["image_b64"]))
        return Image.open(io.BytesIO(raw)).convert("RGB")
    raise ValueError("Missing image_path or image_b64")


def main() -> int:
    model_id = os.environ.get("KEYLESS_D1_MODEL", "LiquidAI/d1-2B-MLX-8bit")
    try:
        from mlx_vlm import load

        t0 = time.perf_counter()
        model, _processor = load(model_id)
        # Compile MLX Metal graph during background warm so the first user utterance is ~88ms.
        try:
            model.system_one("Click.", ROUTE_QUESTIONS)
        except Exception:
            pass
        load_ms = (time.perf_counter() - t0) * 1000.0
    except Exception as exc:
        _emit({"ready": False, "error": str(exc)})
        return 1

    _emit({"ready": True, "model": model_id, "load_ms": round(load_ms, 1)})

    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            req = json.loads(raw)
        except ValueError as exc:
            _emit({"ok": False, "error": f"invalid json: {exc}"})
            continue

        op = str(req.get("op", ""))
        t0 = time.perf_counter()
        try:
            if op == "route":
                transcript = str(req.get("transcript", "")).strip()
                active_app = str(req.get("active_app", "")).strip()
                state = (
                    f"Active app: {active_app}\nUtterance: {transcript}"
                    if active_app
                    else transcript
                )
                out = model.system_one(state, ROUTE_QUESTIONS)
                ans = out["answers"]
                _emit(
                    {
                        "ok": True,
                        "is_command": float(ans["is_command"].get("noul", 0.0)),
                        "intent": str(ans["intent"].get("choice", "ignore")),
                        "intent_confidence": float(ans["intent"].get("confidence", 0.0)),
                        "target": ans["target"].get("text") or "",
                        "target_found": float(ans["target"].get("found", 0.0)),
                        "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                    }
                )
            elif op == "box":
                query = str(req.get("query", "")).strip()
                context = str(req.get("context", "Desktop screenshot"))
                img = _load_image(req)
                out = model.system_one(
                    context,
                    {"loc": {"type": "box", "instructions": query}},
                    media=[img],
                )
                ans = out["answers"]["loc"]
                _emit(
                    {
                        "ok": True,
                        "box": ans.get("box"),
                        "found": float(ans.get("found", 0.0)),
                        "confidence": float(ans.get("confidence", 0.0)),
                        "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                    }
                )
            elif op == "select_ax":
                query = str(req.get("query", "")).strip()
                active_app = str(req.get("active_app", "")).strip()
                cands = req.get("candidates") or []
                criteria: dict[str, str] = {}
                for item in cands[:16]:
                    cid = str(item.get("id", "")).strip()
                    label = str(item.get("label", "")).strip()
                    if cid and label:
                        criteria[cid] = label[:120]
                if not criteria or not query:
                    _emit({"ok": True, "choice": "none", "confidence": 0.0, "latency_ms": 0.0})
                else:
                    criteria["none"] = "None of these UI elements match the user's request"
                    state = (
                        f"Active app: {active_app}\nUser wants to click: {query}"
                        if active_app
                        else f"User wants to click: {query}"
                    )
                    out = model.system_one(
                        state,
                        {
                            "pick": {
                                "type": "choice",
                                "instructions": "Pick the exact UI element the user wants to click, or 'none' if not listed. When multiple similar elements exist (e.g. multiple menu/dots buttons), prefer the one marked near cursor. Never pick a menu trigger when the user asked for a specific menu item.",
                                "criteria": criteria,
                            }
                        },
                    )
                    ans = out["answers"]["pick"]
                    _emit(
                        {
                            "ok": True,
                            "choice": str(ans.get("choice", "none")),
                            "confidence": float(ans.get("confidence", 0.0)),
                            "latency_ms": round((time.perf_counter() - t0) * 1000.0, 1),
                        }
                    )
            elif op == "ping":
                _emit({"ok": True, "pong": True})
            else:
                _emit({"ok": False, "error": f"unknown op: {op!r}"})
        except Exception as exc:
            _emit({"ok": False, "error": str(exc)})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
