"""macOS screen capture via the built-in `screencapture` CLI (no deps).

Returns BGR numpy arrays matching the Linux capturer's contract so the shared
grounding tiers (DOM/OCR/VLM) work unchanged. Screen Recording permission is
required; denial surfaces as RuntimeError with a TCC action.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path


def _load_png(path: Path):  # type: ignore[no-untyped-def]
    try:
        import cv2  # type: ignore[import-not-found]

        img = cv2.imread(str(path), cv2.IMREAD_COLOR)
        if img is not None and img.size > 0:
            return img
    except Exception:
        pass
    try:
        from PIL import Image  # type: ignore[import-not-found]
        import numpy as np

        with Image.open(path) as im:
            rgb = np.asarray(im.convert("RGB"))
        return rgb[:, :, ::-1].copy()
    except Exception as exc:
        raise RuntimeError(f"Could not decode screencapture output: {exc}") from exc


HUD_WINDOW_TITLE = "Keyless HUD"


class macOSScreenSource:
    def __init__(self) -> None:
        self._tmp = Path(tempfile.gettempdir()) / "keyless-screencap.png"

    def permission_state(self):  # type: ignore[no-untyped-def]
        from keyless.platform.base import PermissionState

        return PermissionState.UNKNOWN

    @staticmethod
    def _without_hud(Quartz):  # type: ignore[no-untyped-def]
        """Composite every on-screen window except Keyless's own HUD (visible to the user's
        screenshots, never to the agent). Returns None when the HUD is not on screen."""
        info = Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID
        )
        ids, hud = [], False
        for w in info or ():
            if w.get(Quartz.kCGWindowName) == HUD_WINDOW_TITLE:
                hud = True
            else:
                ids.append(w[Quartz.kCGWindowNumber])
        if not hud:
            return None
        return Quartz.CGWindowListCreateImageFromArray(
            Quartz.CGRectInfinite, ids, Quartz.kCGWindowImageDefault
        )

    def _capture_quartz(self):  # type: ignore[no-untyped-def]
        """Fast (~22ms) in-memory Retina capture; the Keyless HUD is left out."""
        try:
            import Quartz  # type: ignore[import-not-found]
            import numpy as np

            img = self._without_hud(Quartz)
            if img is None:
                img = Quartz.CGDisplayCreateImage(Quartz.CGMainDisplayID())
            if img is None:
                return None
            w = int(Quartz.CGImageGetWidth(img))
            h = int(Quartz.CGImageGetHeight(img))
            bpr = int(Quartz.CGImageGetBytesPerRow(img))
            bpp = int(Quartz.CGImageGetBitsPerPixel(img))
            if w <= 0 or h <= 0 or bpp != 32 or bpr < w * 4:
                return None
            provider = Quartz.CGImageGetDataProvider(img)
            data = Quartz.CGDataProviderCopyData(provider)
            if data is None:
                return None
            buf = np.frombuffer(data, dtype=np.uint8)
            needed = h * bpr
            if buf.size < needed:
                return None
            arr = buf[:needed].reshape((h, bpr // 4, 4))[:, :w, :]
            byte_order = int(Quartz.CGImageGetBitmapInfo(img)) & 0x7000
            if byte_order == 0x2000:  # kCGBitmapByteOrder32Little -> BGRA in memory
                return arr[:, :, :3].copy()
            return arr[:, :, [2, 1, 0]].copy()
        except Exception:
            return None

    def capture_full_desktop(self):  # type: ignore[no-untyped-def]
        fast = self._capture_quartz()
        if fast is not None:
            return fast
        res = subprocess.run(
            ["screencapture", "-x", "-t", "png", str(self._tmp)],
            capture_output=True, timeout=5.0, check=False,
        )
        if res.returncode != 0 or not self._tmp.exists():
            raise RuntimeError(
                "screencapture failed; grant Screen Recording in System Settings > Privacy & Security."
            )
        return _load_png(self._tmp)

    def capture_rect(self, x: int, y: int, width: int, height: int):  # type: ignore[no-untyped-def]
        full = self.capture_full_desktop()
        h, w = full.shape[:2]
        x0 = max(0, min(w - 1, int(x)))
        y0 = max(0, min(h - 1, int(y)))
        x1 = max(x0 + 1, min(w, int(x + width)))
        y1 = max(y0 + 1, min(h, int(y + height)))
        return full[y0:y1, x0:x1].copy()

    def capture_rect_with_full(  # type: ignore[no-untyped-def]
        self, x, y, w, h, desktop_w=None, desktop_h=None, cached_full_bgr=None
    ):
        """Crop logical `(x, y, w, h)` from a Retina-scaled full grab; returns `(crop, full)`."""
        full = cached_full_bgr if cached_full_bgr is not None else self.capture_full_desktop()
        fh, fw = full.shape[:2]
        sx = fw / float(desktop_w) if desktop_w else 1.0
        sy = fh / float(desktop_h) if desktop_h else 1.0
        x0 = max(0, min(fw - 1, round(x * sx)))
        y0 = max(0, min(fh - 1, round(y * sy)))
        x1 = max(x0 + 1, min(fw, round((x + w) * sx)))
        y1 = max(y0 + 1, min(fh, round((y + h) * sy)))
        crop = full[y0:y1, x0:x1]
        if abs(sx - 1.0) > 0.02 or abs(sy - 1.0) > 0.02:
            import cv2  # type: ignore[import-not-found]

            crop = cv2.resize(crop, (max(1, int(w)), max(1, int(h))), interpolation=cv2.INTER_AREA)
        return crop.copy(), full

    def get_active_window_context(self, screen_w, screen_h, desktop_atspi=None):  # type: ignore[no-untyped-def]
        from keyless.platform.linux.screen import ActiveWindowContext

        app_id = ""
        title = ""
        rect = None
        if desktop_atspi is not None and getattr(desktop_atspi, "available", False):
            try:
                raw_app, raw_title = desktop_atspi.get_active_window_info()
                app_id = str(raw_app or "").strip().lower()
                title = str(raw_title or "").strip()
            except Exception:
                pass
            get_rect = getattr(desktop_atspi, "get_active_window_rect", None)
            if callable(get_rect):
                try:
                    r = get_rect()
                    if r is not None and r[2] > 1 and r[3] > 1:
                        rect = (int(r[0]), int(r[1]), int(r[2]), int(r[3]))
                except Exception:
                    pass
        if not app_id:
            try:
                from AppKit import NSWorkspace  # type: ignore[import-not-found]

                front = NSWorkspace.sharedWorkspace().frontmostApplication()
                app_id = str(front.localizedName() or "").strip().lower() if front else ""
            except ImportError:
                pass
        return ActiveWindowContext(app_id=app_id, title=title, rect=rect)

    def close(self) -> None:
        return None


def monitor_at_point(layout, x: float, y: float):  # type: ignore[no-untyped-def]
    for mon in layout.monitors:
        if mon.x <= x < (mon.x + mon.width) and mon.y <= y < (mon.y + mon.height):
            return mon
    return layout.primary
