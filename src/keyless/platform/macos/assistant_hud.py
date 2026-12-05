"""Native macOS floating desktop HUD (NSPanel) for live voice + LLM feedback.

Renders a non-activating, click-through dark glass overlay near the top-center
of the primary display across all Spaces and full-screen apps. Shows:
- Live microphone activity meter + partial/final transcript.
- Cluely-style LLM reasoning/action badge and response card.

Runs as a standalone accessory subprocess that exits automatically when its
parent PID disappears (reliability rule: no orphan helpers).
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

_PHASE_LABELS = {
    "thinking": "Thinking",
    "acting": "Action",
    "responding": "Assistant",
    "error": "Error",
}


@dataclass(frozen=True)
class HudViewState:
    visible: bool
    rms: float
    transcript: str
    transcript_final: bool
    phase: str
    badge: str
    reasoning: str
    response: str


def _read_json(path: Path) -> dict[str, Any] | None:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def compute_hud_state(
    data_dir: Path,
    *,
    now_s: float | None = None,
    now_ns: int | None = None,
) -> HudViewState:
    """Pure state computation from ``level.json``, ``transcript.json``, and ``assistant.json``."""
    t_s = time.time() if now_s is None else float(now_s)
    t_ns = time.monotonic_ns() if now_ns is None else int(now_ns)

    rms = 0.0
    lvl = _read_json(data_dir / "level.json")
    if lvl is not None:
        age = max(0.0, t_s - float(lvl.get("timestamp_s", 0.0)))
        if age < 0.6:
            rms = max(0.0, min(1.0, float(lvl.get("rms", 0.0))))

    transcript = ""
    transcript_final = True
    tr = _read_json(data_dir / "transcript.json")
    if tr is not None:
        ts_ns = int(tr.get("timestamp_ns", 0))
        age = max(0.0, (t_ns - ts_ns) / 1_000_000_000.0) if ts_ns > 0 else 999.0
        final = bool(tr.get("final", True))
        if age < (4.5 if final else 2.5):
            transcript = str(tr.get("text", "")).strip()
            transcript_final = final

    phase = ""
    reasoning = ""
    response = ""
    asst = _read_json(data_dir / "assistant.json")
    if asst is not None:
        raw_phase = str(asst.get("phase", "")).strip().lower()
        age = max(0.0, t_s - float(asst.get("timestamp_s", 0.0)))
        window = 20.0 if raw_phase == "thinking" else 10.0
        if raw_phase and raw_phase != "idle" and age < window:
            phase = raw_phase
            reasoning = str(asst.get("reasoning", "")).strip()
            response = str(asst.get("response", "")).strip()
            if not response and phase == "thinking":
                response = str(asst.get("transcript", "")).strip() or "Working on it..."

    loud = rms > 0.012
    visible = bool(loud or transcript or phase)
    badge = _PHASE_LABELS.get(phase, phase.capitalize()) if phase else ("Listening" if loud else "")
    return HudViewState(
        visible=visible,
        rms=rms,
        transcript=transcript,
        transcript_final=transcript_final,
        phase=phase,
        badge=badge,
        reasoning=reasoning,
        response=response,
    )


def _parent_alive(parent_pid: int) -> bool:
    if parent_pid <= 1:
        return True
    try:
        os.kill(parent_pid, 0)
        return True
    except OSError:
        return False


class NativeAssistantHud:
    """Parent-side controller that spawns and tears down the macOS HUD helper."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self._proc: subprocess.Popen[bytes] | None = None

    def start(self) -> bool:
        if sys.platform != "darwin":
            return False
        if self._proc is not None and self._proc.poll() is None:
            return True
        try:
            self._proc = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "keyless.platform.macos.assistant_hud",
                    str(self.data_dir),
                    str(os.getpid()),
                ],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return True
        except OSError:
            self._proc = None
            return False

    def stop(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.terminate()
            proc.wait(timeout=1.0)
        except Exception:
            try:
                proc.kill()
            except OSError:
                pass


def _run_panel(data_dir: Path, parent_pid: int) -> None:
    import objc
    from AppKit import (
        NSAppearance,
        NSAppearanceNameVibrantDark,
        NSApplication,
        NSApplicationActivationPolicyAccessory,
        NSBackingStoreBuffered,
        NSBezierPath,
        NSColor,
        NSFont,
        NSFontAttributeName,
        NSForegroundColorAttributeName,
        NSMakeRect,
        NSMutableParagraphStyle,
        NSPanel,
        NSParagraphStyleAttributeName,
        NSScreen,
        NSStatusWindowLevel,
        NSTimer,
        NSView,
        NSViewHeightSizable,
        NSViewWidthSizable,
        NSVisualEffectBlendingModeBehindWindow,
        NSVisualEffectMaterialHUDWindow,
        NSVisualEffectStateActive,
        NSVisualEffectView,
        NSWindowCollectionBehaviorCanJoinAllSpaces,
        NSWindowCollectionBehaviorFullScreenAuxiliary,
        NSWindowCollectionBehaviorStationary,
        NSWindowSharingNone,
        NSWindowStyleMaskBorderless,
        NSWindowStyleMaskNonactivatingPanel,
    )

    NSString = objc.lookUpClass("NSString")
    panel_w = 460.0
    pill_h = 42.0
    state_box: dict[str, Any] = {
        "hud": HudViewState(False, 0.0, "", True, "", "", "", ""),
        "smooth_rms": 0.0,
        "phase_t": 0.0,
        "visible": False,
        "height": pill_h,
    }

    def _badge_colors(phase: str):
        if phase == "thinking":
            return (
                NSColor.colorWithRed_green_blue_alpha_(0.47, 0.70, 1.0, 0.22),
                NSColor.colorWithRed_green_blue_alpha_(0.55, 0.76, 1.0, 1.0),
            )
        if phase == "error":
            return (
                NSColor.colorWithRed_green_blue_alpha_(1.0, 0.46, 0.46, 0.22),
                NSColor.colorWithRed_green_blue_alpha_(1.0, 0.58, 0.58, 1.0),
            )
        return (
            NSColor.colorWithRed_green_blue_alpha_(0.43, 0.88, 0.66, 0.20),
            NSColor.colorWithRed_green_blue_alpha_(0.44, 0.88, 0.66, 1.0),
        )

    class HudCanvas(NSView):
        def isFlipped(self):
            return True

        def drawRect_(self, _rect):
            hud: HudViewState = state_box["hud"]
            if not hud.visible:
                return
            bounds = self.bounds()
            w, h = bounds.size.width, bounds.size.height

            # Semi-transparent dark glass tint + specular rim over NSVisualEffectView blur
            bg = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                NSMakeRect(0.5, 0.5, w - 1.0, h - 1.0), 18.0, 18.0
            )
            NSColor.colorWithRed_green_blue_alpha_(0.04, 0.055, 0.05, 0.34).setFill()
            bg.fill()
            NSColor.colorWithWhite_alpha_(1.0, 0.22).setStroke()
            bg.setLineWidth_(1.0)
            bg.stroke()

            # Top row: animated level bars + live transcript or badge
            rms = float(state_box["smooth_rms"])
            t = float(state_box["phase_t"])
            bars = 14
            bar_x = 16.0
            for idx in range(bars):
                wave = 0.5 + 0.5 * math.sin(t * 7.0 + idx * 0.55)
                amp = max(0.14, min(1.0, rms * 10.0 * (0.45 + 0.55 * wave)))
                if hud.phase == "thinking":
                    amp = 0.25 + 0.45 * wave
                bh = 4.0 + amp * 14.0
                by = 21.0 - bh * 0.5
                rect = NSMakeRect(bar_x + idx * 5.0, by, 3.0, bh)
                NSColor.colorWithRed_green_blue_alpha_(0.44, 0.88, 0.66, 0.45 + 0.55 * amp).setFill()
                NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(rect, 1.5, 1.5).fill()

            # Header text (transcript or status)
            header = hud.transcript or (hud.badge or "Keyless")
            hdr_attrs = {
                NSFontAttributeName: NSFont.systemFontOfSize_weight_(13.0, 0.25),
                NSForegroundColorAttributeName: NSColor.colorWithWhite_alpha_(
                    0.96 if hud.transcript_final else 0.72, 1.0
                ),
            }
            NSString.stringWithString_(header[:62]).drawInRect_withAttributes_(
                NSMakeRect(96.0, 12.0, w - 112.0, 20.0), hdr_attrs
            )

            # Expandable Cluely-style LLM reasoning + response section
            if hud.phase:
                # Subtle divider
                NSColor.colorWithWhite_alpha_(1.0, 0.10).setFill()
                NSBezierPath.fillRect_(NSMakeRect(14.0, pill_h, w - 28.0, 1.0))

                # Phase pill
                bg_col, fg_col = _badge_colors(hud.phase)
                badge_txt = hud.badge or hud.phase
                badge_w = max(62.0, min(110.0, len(badge_txt) * 7.6 + 18.0))
                bg_col.setFill()
                NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                    NSMakeRect(16.0, pill_h + 10.0, badge_w, 20.0), 10.0, 10.0
                ).fill()
                b_style = NSMutableParagraphStyle.alloc().init()
                b_style.setAlignment_(1)
                NSString.stringWithString_(badge_txt).drawInRect_withAttributes_(
                    NSMakeRect(16.0, pill_h + 12.0, badge_w, 16.0),
                    {
                        NSFontAttributeName: NSFont.systemFontOfSize_weight_(11.0, 0.35),
                        NSForegroundColorAttributeName: fg_col,
                        NSParagraphStyleAttributeName: b_style,
                    },
                )

                if hud.reasoning:
                    NSString.stringWithString_(hud.reasoning[:72]).drawInRect_withAttributes_(
                        NSMakeRect(16.0 + badge_w + 10.0, pill_h + 12.0, w - badge_w - 42.0, 18.0),
                        {
                            NSFontAttributeName: NSFont.systemFontOfSize_weight_(11.5, 0.0),
                            NSForegroundColorAttributeName: NSColor.colorWithWhite_alpha_(0.68, 1.0),
                        },
                    )

                if hud.response:
                    p_style = NSMutableParagraphStyle.alloc().init()
                    p_style.setLineBreakMode_(0)
                    NSString.stringWithString_(hud.response[:280]).drawInRect_withAttributes_(
                        NSMakeRect(16.0, pill_h + 38.0, w - 32.0, h - pill_h - 48.0),
                        {
                            NSFontAttributeName: NSFont.systemFontOfSize_weight_(13.0, 0.0),
                            NSForegroundColorAttributeName: NSColor.colorWithWhite_alpha_(0.95, 1.0),
                            NSParagraphStyleAttributeName: p_style,
                        },
                    )

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)

    panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(0, 0, panel_w, pill_h),
        NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
        NSBackingStoreBuffered,
        False,
    )
    panel.setFloatingPanel_(True)
    panel.setLevel_(NSStatusWindowLevel)
    panel.setOpaque_(False)
    panel.setHasShadow_(True)
    panel.setBackgroundColor_(NSColor.clearColor())
    panel.setIgnoresMouseEvents_(True)
    panel.setHidesOnDeactivate_(False)
    # Exclude the HUD from screen capture (Quartz / screencapture / ScreenCaptureKit)
    # so OCR and visual grounding can never read or click Keyless's own overlay.
    panel.setSharingType_(NSWindowSharingNone)
    panel.setCollectionBehavior_(
        NSWindowCollectionBehaviorCanJoinAllSpaces
        | NSWindowCollectionBehaviorFullScreenAuxiliary
        | NSWindowCollectionBehaviorStationary
    )

    panel.setAppearance_(NSAppearance.appearanceNamed_(NSAppearanceNameVibrantDark))

    glass = NSVisualEffectView.alloc().initWithFrame_(NSMakeRect(0, 0, panel_w, pill_h))
    glass.setMaterial_(NSVisualEffectMaterialHUDWindow)
    glass.setBlendingMode_(NSVisualEffectBlendingModeBehindWindow)
    glass.setState_(NSVisualEffectStateActive)
    glass.setWantsLayer_(True)
    if glass.layer() is not None:
        glass.layer().setCornerRadius_(18.0)
        glass.layer().setMasksToBounds_(True)

    view = HudCanvas.alloc().initWithFrame_(NSMakeRect(0, 0, panel_w, pill_h))
    view.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
    glass.addSubview_(view)
    panel.setContentView_(glass)

    def _position_panel(height: float) -> None:
        screen = NSScreen.mainScreen()
        if screen is None:
            return
        vf = screen.visibleFrame()
        x = vf.origin.x + (vf.size.width - panel_w) * 0.5
        y = vf.origin.y + vf.size.height - height - 14.0
        panel.setFrame_display_(NSMakeRect(x, y, panel_w, height), True)
        glass.setFrame_(NSMakeRect(0, 0, panel_w, height))
        view.setFrame_(NSMakeRect(0, 0, panel_w, height))

    class Ticker(objc.lookUpClass("NSObject")):
        def tick_(self, _timer):
            if not _parent_alive(parent_pid):
                app.terminate_(None)
                return
            hud = compute_hud_state(data_dir)
            state_box["hud"] = hud
            state_box["smooth_rms"] = state_box["smooth_rms"] * 0.65 + hud.rms * 0.35
            state_box["phase_t"] += 0.05

            if hud.visible:
                lines = max(1, min(4, math.ceil(len(hud.response) / 58))) if hud.response else 0
                target_h = pill_h + (44.0 + lines * 19.0 if hud.phase else 0.0)
                if not state_box["visible"] or abs(target_h - state_box["height"]) > 1.0:
                    state_box["height"] = target_h
                    _position_panel(target_h)
                if not state_box["visible"]:
                    panel.orderFrontRegardless()
                    state_box["visible"] = True
                view.setNeedsDisplay_(True)
            elif state_box["visible"]:
                panel.orderOut_(None)
                state_box["visible"] = False

    ticker = Ticker.alloc().init()
    NSTimer.scheduledTimerWithTimeInterval_target_selector_userInfo_repeats_(
        0.05, ticker, "tick:", None, True
    )
    app.run()


def main() -> int:
    if len(sys.argv) < 2:
        return 2
    data_dir = Path(sys.argv[1])
    parent_pid = int(sys.argv[2]) if len(sys.argv) >= 3 else 0
    _run_panel(data_dir, parent_pid)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
