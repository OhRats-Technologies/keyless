"""Floating drag tile shown beside System Settings, like Hex's permission guide.

Runs as its own accessory-app process (``python -m keyless.platform.macos.drag_guide``)
so AppKit owns a main thread. The tile is a draggable file URL: drop it onto the
Privacy list to add the app without hunting for it in a file picker.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

_PIDFILE = Path(os.environ.get("TMPDIR", "/tmp")) / "keyless-drag-guide.pid"


def drag_target() -> Path:
    """The thing macOS attributes permissions to: enclosing .app, else the real interpreter."""
    exe = Path(sys.executable).resolve()
    for parent in exe.parents:
        if parent.suffix == ".app":
            return parent
    return exe


def show_drag_guide(pane: str = "input_monitoring", step_name: str = "Input Monitoring") -> bool:
    """Launch the helper unless one is already up. Returns True when a helper is running."""
    try:
        pid = int(_PIDFILE.read_text())
        os.kill(pid, 0)
        return True
    except (OSError, ValueError):
        pass
    proc = subprocess.Popen(
        [sys.executable, "-m", "keyless.platform.macos.drag_guide", str(drag_target()), step_name],
        stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    _PIDFILE.write_text(str(proc.pid))
    return True


def _run(target: str, step_name: str) -> None:
    import objc
    from AppKit import (
        NSApplication, NSApplicationActivationPolicyAccessory, NSBackingStoreBuffered, NSColor,
        NSDragOperationCopy, NSFont, NSImageView, NSMakeRect, NSPanel, NSPasteboardItem,
        NSScreen, NSTextField, NSView, NSWindowStyleMaskBorderless, NSWorkspace,
        NSDraggingItem, NSFloatingWindowLevel, NSTimer,
    )
    from Foundation import NSURL
    from Quartz import CGWindowListCopyWindowInfo, kCGNullWindowID, kCGWindowListOptionOnScreenOnly

    class Tile(NSView):
        def initWithFrame_(self, frame):
            self = objc.super(Tile, self).initWithFrame_(frame)
            icon = NSWorkspace.sharedWorkspace().iconForFile_(target)
            iv = NSImageView.alloc().initWithFrame_(NSMakeRect(14, 40, 56, 56))
            iv.setImage_(icon)
            self.addSubview_(iv)
            label = NSTextField.labelWithString_(Path(target).stem[:14])
            label.setFrame_(NSMakeRect(0, 18, 84, 18))
            label.setAlignment_(1)
            label.setTextColor_(NSColor.whiteColor())
            label.setFont_(NSFont.systemFontOfSize_(11))
            self.addSubview_(label)
            hint = NSTextField.labelWithString_("drag me into the list")
            hint.setFrame_(NSMakeRect(0, 2, 84, 14))
            hint.setAlignment_(1)
            hint.setTextColor_(NSColor.colorWithWhite_alpha_(0.7, 1.0))
            hint.setFont_(NSFont.systemFontOfSize_(9))
            self.addSubview_(hint)
            return self

        def mouseDown_(self, event):
            pb = NSPasteboardItem.alloc().init()
            pb.setString_forType_(NSURL.fileURLWithPath_(target).absoluteString(), "public.file-url")
            item = NSDraggingItem.alloc().initWithPasteboardWriter_(pb)
            item.setDraggingFrame_contents_(NSMakeRect(14, 40, 56, 56), NSWorkspace.sharedWorkspace().iconForFile_(target))
            self.beginDraggingSessionWithItems_event_source_([item], event, self)

        def draggingSession_sourceOperationMaskForDraggingContext_(self, session, ctx):
            return NSDragOperationCopy

        def draggingSession_endedAtPoint_operation_(self, session, point, op):
            if op:  # dropped successfully
                NSApplication.sharedApplication().terminate_(None)

    app = NSApplication.sharedApplication()
    app.setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    screen = NSScreen.mainScreen().frame()
    panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(screen.size.width / 2 - 42, 120, 84, 104), NSWindowStyleMaskBorderless, NSBackingStoreBuffered, False)
    panel.setLevel_(NSFloatingWindowLevel)
    panel.setBackgroundColor_(NSColor.colorWithWhite_alpha_(0.12, 0.95))
    panel.setOpaque_(False)
    panel.setMovableByWindowBackground_(False)
    panel.setHidesOnDeactivate_(False)
    panel.setContentView_(Tile.alloc().initWithFrame_(NSMakeRect(0, 0, 84, 104)))
    panel.orderFrontRegardless()

    def follow(_timer):
        """Sit beside System Settings; close once it goes away."""
        for w in CGWindowListCopyWindowInfo(kCGWindowListOptionOnScreenOnly, kCGNullWindowID) or []:
            if w.get("kCGWindowOwnerName") == "System Settings" and w.get("kCGWindowLayer") == 0:
                b = w["kCGWindowBounds"]
                x = b["X"] + b["Width"] + 12
                if x + 84 > screen.size.width:
                    x = b["X"] - 96
                y = screen.size.height - (b["Y"] + b["Height"]) + 40
                panel.setFrameOrigin_((x, max(y, 40)))
                return
        if getattr(follow, "seen", False):
            app.terminate_(None)

    follow.seen = False
    def tick(t):
        found = any(w.get("kCGWindowOwnerName") == "System Settings"
                    for w in CGWindowListCopyWindowInfo(kCGWindowListOptionOnScreenOnly, kCGNullWindowID) or [])
        if found:
            follow.seen = True
        follow(t)

    NSTimer.scheduledTimerWithTimeInterval_repeats_block_(0.4, True, tick)
    NSTimer.scheduledTimerWithTimeInterval_repeats_block_(180.0, False, lambda _t: app.terminate_(None))
    app.run()


if __name__ == "__main__":
    _run(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "Input Monitoring")
