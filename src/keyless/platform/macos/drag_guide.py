"""Floating permission guide beside System Settings (port of Hex's permission_guide.m).

A helper accessory process (``python -m keyless.platform.macos.drag_guide``) shows a
card pinned to the bottom-right of the System Settings window: one instruction line
and a list-row tile (app icon + name) that is dragged straight into the Privacy list.
The tile always represents the Keyless *app bundle*, never the Python interpreter.
It hides while another app is in front, reopens the pane if Settings is closed, and
quits once the tile is dropped or Settings goes away for good.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

_PIDFILE = Path(os.environ.get("TMPDIR", "/tmp")) / "keyless-drag-guide.pid"
_BUNDLE_NAME = "Keyless.app"
_LIST_NAMES = {
    "input_monitoring": "Input Monitoring",
    "accessibility": "Accessibility",
    "screen_capture": "Screen & System Audio Recording",
}
_PANE_URLS = {
    "input_monitoring": "Privacy_ListenEvent",
    "accessibility": "Privacy_Accessibility",
    "screen_capture": "Privacy_ScreenCapture",
}


def drag_target() -> Path | None:
    """The Keyless.app bundle to offer: the running bundle, else the installed one."""
    exe = Path(sys.executable).resolve()
    for parent in exe.parents:
        if parent.suffix == ".app" and parent.name == _BUNDLE_NAME:
            return parent
    for base in (
        Path.home() / "Applications",
        Path("/Applications"),
        Path.home() / "Library" / "Application Support" / "Keyless",
    ):
        candidate = base / _BUNDLE_NAME
        if candidate.is_dir():
            return candidate
    return None


def show_drag_guide(step: str = "input_monitoring") -> bool:
    """Launch the helper unless one is already up. False when no Keyless.app exists."""
    target = drag_target()
    if target is None:
        return False
    try:
        os.kill(int(_PIDFILE.read_text()), 0)
        return True
    except (OSError, ValueError):
        pass
    proc = subprocess.Popen(
        [sys.executable, "-m", "keyless.platform.macos.drag_guide", str(target), step],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    _PIDFILE.write_text(str(proc.pid))
    return True


def _run(target: str, step: str) -> None:
    import math

    import objc
    from AppKit import (
        NSApplication, NSApplicationActivationPolicyAccessory, NSBackingStoreBuffered, NSBezierPath,
        NSColor, NSCursor, NSDragOperationCopy, NSDraggingItem, NSFileManager, NSFloatingWindowLevel,
        NSFont, NSFontAttributeName, NSForegroundColorAttributeName, NSMakeRect, NSMakeSize, NSPanel,
        NSScreen, NSTextField, NSTimer, NSView, NSWindowCollectionBehaviorCanJoinAllSpaces,
        NSWindowCollectionBehaviorFullScreenAuxiliary, NSWindowStyleMaskBorderless,
        NSWindowStyleMaskNonactivatingPanel, NSWorkspace,
    )
    from Foundation import NSURL
    from Quartz import (
        CGWindowListCopyWindowInfo, kCGNullWindowID, kCGWindowListExcludeDesktopElements,
        kCGWindowListOptionOnScreenOnly,
    )

    url = NSURL.fileURLWithPath_(target)
    name = NSFileManager.defaultManager().displayNameAtPath_(target)
    if name.endswith(".app"):
        name = name[:-4]
    list_name = _LIST_NAMES.get(step, "Privacy")
    icon = NSWorkspace.sharedWorkspace().iconForFile_(target)
    icon.setSize_(NSMakeSize(32, 32))
    panel_w, panel_h = 480, 116
    state = {"seen": False, "dropped": False}

    class Tile(NSView):
        def acceptsFirstMouse_(self, _event):
            return True

        def resetCursorRects(self):
            self.addCursorRect_cursor_(self.bounds(), NSCursor.openHandCursor())

        def drawRect_(self, _rect):
            dark = "Dark" in str(self.effectiveAppearance().name())
            bg = NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(self.bounds(), 8, 8)
            NSColor.colorWithWhite_alpha_(0.18 if dark else 0.89, 1).setFill()
            bg.fill()
            NSColor.colorWithWhite_alpha_(1 if dark else 0, 0.10).setStroke()
            bg.stroke()
            icon.drawInRect_(NSMakeRect(10, 6, 32, 32))
            attrs = {
                NSFontAttributeName: NSFont.systemFontOfSize_weight_(13, 0.3),
                NSForegroundColorAttributeName: NSColor.colorWithWhite_alpha_(0.94 if dark else 0.12, 1),
            }
            name_str = objc.lookUpClass("NSString").stringWithString_(name)
            name_str.drawAtPoint_withAttributes_((52, 14), attrs)

        def mouseDown_(self, event):
            self._down = event

        def mouseDragged_(self, event):
            down = getattr(self, "_down", None)
            if down is None:
                return
            dx = event.locationInWindow().x - down.locationInWindow().x
            dy = event.locationInWindow().y - down.locationInWindow().y
            if math.hypot(dx, dy) < 3:
                return
            item = NSDraggingItem.alloc().initWithPasteboardWriter_(url)
            item.setDraggingFrame_contents_(self.bounds(), icon)
            session = self.beginDraggingSessionWithItems_event_source_([item], down, self)
            session.setAnimatesToStartingPositionsOnCancelOrFail_(True)
            self._down = None

        def draggingSession_sourceOperationMaskForDraggingContext_(self, _session, _ctx):
            return NSDragOperationCopy

        def draggingSession_endedAtPoint_operation_(self, _session, _point, op):
            if op:
                state["dropped"] = True

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)

    panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(0, 0, panel_w, panel_h),
        NSWindowStyleMaskBorderless | NSWindowStyleMaskNonactivatingPanel,
        NSBackingStoreBuffered, False,
    )
    panel.setFloatingPanel_(True)
    panel.setLevel_(NSFloatingWindowLevel)
    panel.setCollectionBehavior_(
        NSWindowCollectionBehaviorCanJoinAllSpaces | NSWindowCollectionBehaviorFullScreenAuxiliary
    )
    panel.setOpaque_(False)
    panel.setBackgroundColor_(NSColor.clearColor())
    panel.setHasShadow_(True)
    panel.setHidesOnDeactivate_(False)
    panel.setReleasedWhenClosed_(False)

    content = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, panel_w, panel_h))
    content.setWantsLayer_(True)
    layer = content.layer()
    layer.setBackgroundColor_(NSColor.controlBackgroundColor().CGColor())
    layer.setCornerRadius_(20)
    layer.setBorderWidth_(1)
    layer.setBorderColor_(NSColor.colorWithWhite_alpha_(0, 0.10).CGColor())

    label = NSTextField.labelWithString_(f"↑  Drag {name} into the {list_name} list above")
    label.setFrame_(NSMakeRect(18, 73, panel_w - 36, 24))
    label.setFont_(NSFont.systemFontOfSize_weight_(13, 0.23))
    label.setTextColor_(NSColor.labelColor())
    content.addSubview_(label)
    content.addSubview_(Tile.alloc().initWithFrame_(NSMakeRect(18, 17, panel_w - 36, 44)))
    panel.setContentView_(content)

    def settings_frame():
        best = None
        windows = CGWindowListCopyWindowInfo(
            kCGWindowListOptionOnScreenOnly | kCGWindowListExcludeDesktopElements, kCGNullWindowID
        ) or []
        for w in windows:
            if w.get("kCGWindowOwnerName") not in ("System Settings", "System Preferences"):
                continue
            if w.get("kCGWindowLayer") != 0:
                continue
            b = w["kCGWindowBounds"]
            if b["Width"] < 300 or b["Height"] < 200:
                continue
            if best is None or b["Width"] * b["Height"] > best["Width"] * best["Height"]:
                best = b
        return best

    def settings_frontmost():
        front = NSWorkspace.sharedWorkspace().frontmostApplication()
        return front is not None and front.bundleIdentifier() == "com.apple.systempreferences"

    def tick(_timer):
        if state["dropped"]:
            app.terminate_(None)
            return
        b = settings_frame()
        if b is None:
            panel.orderOut_(None)
            if state["seen"]:
                app.terminate_(None)
            return
        state["seen"] = True
        if not settings_frontmost():
            panel.orderOut_(None)
            return
        primary_h = NSScreen.screens()[0].frame().size.height
        left, bottom = b["X"], primary_h - b["Y"] - b["Height"]
        x = left + b["Width"] - panel_w - 16
        y = bottom + 16
        panel.setFrameOrigin_((x, y))
        panel.orderFrontRegardless()

    NSTimer.scheduledTimerWithTimeInterval_repeats_block_(0.12, True, tick)
    NSTimer.scheduledTimerWithTimeInterval_repeats_block_(180.0, False, lambda _t: app.terminate_(None))
    app.run()


if __name__ == "__main__":
    _run(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "input_monitoring")
