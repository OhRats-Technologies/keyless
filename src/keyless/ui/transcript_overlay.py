"""Click-through transcript & Silent Mode HUD overlay for X11 and XWayland.

Mirrors ``gaze_overlay.py``: creates one always-mapped, click-through transparent
surface per monitor at startup and paints directly with QPainter. In Silent Mode it
draws both a structured bottom-center HUD card (with next-up options) and an on-screen
target highlight box/reticle directly over the proposed UI element so the user can
verify the exact target before confirming with a long blink.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPen, QScreen
from PySide6.QtWidgets import QApplication, QWidget

from keyless.config.paths import AppPaths, current_paths
from keyless.ipc.transcript import TranscriptState, read_transcript

TRANSCRIPT_TTL_S = 6.0
SILENT_PROPOSAL_TTL_S = 25.0
SILENT_DONE_TTL_S = 3.5
OVERLAY_WIDTH = 760
OVERLAY_MARGIN = 40
OVERLAY_PAD_X = 20
OVERLAY_PAD_Y = 14


def _alive(pid: int) -> bool:
    if pid <= 1:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def _pidfile_path(paths: AppPaths) -> Path:
    return paths.logs_dir / "transcript-overlay.pid"


def _read_live_pid(pidfile: Path) -> int | None:
    try:
        pid = int(pidfile.read_text().strip())
    except (OSError, ValueError):
        return None
    return pid if _alive(pid) else None


class TranscriptOverlay(QWidget):
    """Always-mapped click-through monitor overlay for captions, Silent Mode HUD, and target reticle."""

    def __init__(
        self,
        path,
        *,
        screen: QScreen | None = None,
        parent_pid: int | None = None,
    ) -> None:
        super().__init__()
        self.path = Path(path)
        self.parent_pid = parent_pid
        self._screen = screen or QGuiApplication.primaryScreen()
        self.window_geometry = (
            self._screen.availableGeometry()
            if self._screen is not None
            else QRect(0, 0, 1920, 1080)
        )

        self._last_seq = 0
        self._shown_at = 0.0
        self._current_ttl_s = TRANSCRIPT_TTL_S
        self._visible_text = ""
        self._source = "parakeet"
        self._meta: dict[str, Any] = {}
        self._silent_idle_pill = False

        self._eyebrow_font = QFont("Inter", 9, QFont.Weight.DemiBold)
        self._primary_font = QFont("Inter", 15, QFont.Weight.DemiBold)
        self._body_font = QFont("Inter", 12, QFont.Weight.Normal)
        self._alt_font = QFont("Inter", 10, QFont.Weight.Normal)
        self._hint_font = QFont("Inter", 9, QFont.Weight.Medium)
        self._tag_font = QFont("Inter", 9, QFont.Weight.DemiBold)

        flags = (
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        if os.environ.get("XDG_SESSION_TYPE", "").lower() != "wayland":
            flags |= Qt.WindowType.BypassWindowManagerHint
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        screen_name = self._screen.name() if self._screen is not None else "default"
        self.setWindowTitle(f"Keyless HUD ({screen_name})")
        self.setGeometry(self.window_geometry)

        # Show a recent message immediately on startup (e.g. "Silent mode active")
        initial = read_transcript(self.path)
        if initial is not None:
            self._last_seq = initial.seq
            if initial.age_s <= 15.0:
                self._apply_state(initial, time.monotonic())

        self._timer = QTimer(self)
        self._timer.setInterval(60)
        self._timer.timeout.connect(self._poll)
        self._timer.start()

        self._watchdog = QTimer(self)
        self._watchdog.setInterval(1000)
        self._watchdog.timeout.connect(self._check_parent)
        self._watchdog.start()

    def _apply_state(self, state: TranscriptState, now: float) -> None:
        self._source = state.source
        self._meta = dict(state.meta) if isinstance(state.meta, dict) else {}
        self._visible_text = state.text
        self._shown_at = now
        if state.source == "silent_blink":
            mode = str(self._meta.get("mode") or "act")
            self._silent_idle_pill = mode == "ready"
            if mode in ("done", "error"):
                self._current_ttl_s = SILENT_DONE_TTL_S
            elif mode == "confirm":
                self._current_ttl_s = 10.5
            else:
                self._current_ttl_s = SILENT_PROPOSAL_TTL_S
        else:
            self._silent_idle_pill = False
            self._current_ttl_s = TRANSCRIPT_TTL_S
        self.raise_()
        self.update()

    def _poll(self) -> None:
        state = read_transcript(self.path)
        now = time.monotonic()
        if state is not None and state.seq > self._last_seq:
            self._last_seq = state.seq
            if state.age_s <= 15.0:
                self._apply_state(state, now)
        if self._visible_text and (now - self._shown_at) > self._current_ttl_s:
            if self._source == "silent_blink":
                # Collapse gracefully into the minimal ready pill instead of vanishing silently
                if not self._silent_idle_pill:
                    self._silent_idle_pill = True
                    self._meta = {
                        "mode": "ready",
                        "primary": "Silent mode ready",
                        "hint": "Long blink: Act · Head R: Navigate · Head U/D: Scroll",
                    }
                    self._visible_text = "Silent mode ready"
                    self._shown_at = now
                    self._current_ttl_s = 3600.0
                    self.update()
            else:
                self._visible_text = ""
                self._meta = {}
                self.update()

    def _mode_colors(self, mode: str) -> tuple[QColor, str]:
        if mode == "confirm":
            return QColor(235, 87, 87, 245), "CONFIRM DESTRUCTIVE ACTION"
        if mode == "navigate":
            return QColor(78, 154, 241, 240), "SILENT MODE · NAVIGATE"
        if mode == "done":
            return QColor(88, 188, 128, 240), "SILENT MODE · DONE"
        if mode == "error":
            return QColor(235, 87, 87, 240), "SILENT MODE · ERROR"
        if mode == "busy":
            return QColor(217, 154, 43, 240), "SILENT MODE · THINKING"
        if mode == "ready":
            return QColor(88, 188, 128, 220), "SILENT MODE"
        return QColor(209, 98, 43, 245), "SILENT MODE · ACTION"

    def _paint_target_highlight(self, painter: QPainter, target: dict[str, Any], accent: QColor) -> None:
        try:
            gx = float(target["x"])
            gy = float(target["y"])
        except (KeyError, TypeError, ValueError):
            return
        local_x = gx - float(self.window_geometry.x())
        local_y = gy - float(self.window_geometry.y())
        if not (0.0 <= local_x <= self.width() and 0.0 <= local_y <= self.height()):
            return

        tw = float(target.get("w") or 0.0)
        th = float(target.get("h") or 0.0)
        destructive = bool(target.get("destructive", False))

        painter.save()
        if tw >= 10.0 and th >= 10.0:
            box_w = min(float(self.width()) * 0.65, tw + 10.0)
            box_h = min(float(self.height()) * 0.45, th + 10.0)
            rect = QRectF(local_x - box_w * 0.5, local_y - box_h * 0.5, box_w, box_h)
            fill = QColor(accent.red(), accent.green(), accent.blue(), 34)
            painter.setBrush(fill)
            painter.setPen(QPen(accent, 2.5))
            painter.drawRoundedRect(rect, 7.0, 7.0)
            anchor_top = rect.top()
            anchor_left = rect.left()
        else:
            r = 22.0
            fill = QColor(accent.red(), accent.green(), accent.blue(), 38)
            painter.setBrush(fill)
            painter.setPen(QPen(accent, 2.5))
            painter.drawEllipse(QPointF(local_x, local_y), r, r)
            painter.setBrush(accent)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.drawEllipse(QPointF(local_x, local_y), 4.0, 4.0)
            anchor_top = local_y - r
            anchor_left = local_x - r

        tag = "Long blink: CONFIRM" if destructive else "Long blink: Yes"
        painter.setFont(self._tag_font)
        fm = QFontMetrics(self._tag_font)
        tag_w = fm.horizontalAdvance(tag) + 18
        tag_h = fm.height() + 8
        tx = max(8.0, min(float(self.width()) - tag_w - 8.0, anchor_left))
        ty = anchor_top - tag_h - 6.0 if anchor_top > tag_h + 12.0 else anchor_top + 8.0
        tag_rect = QRectF(tx, ty, tag_w, tag_h)
        painter.setBrush(QColor(18, 18, 20, 236))
        painter.setPen(QPen(accent, 1.4))
        painter.drawRoundedRect(tag_rect, 5.0, 5.0)
        painter.setPen(QColor(244, 242, 236))
        painter.drawText(tag_rect, Qt.AlignmentFlag.AlignCenter, tag)
        painter.restore()

    def _paint_idle_pill(self, painter: QPainter) -> None:
        text = "Silent mode  ·  Long blink: Act  ·  Head R: Navigate  ·  Head U/D: Scroll"
        painter.setFont(self._hint_font)
        fm = QFontMetrics(self._hint_font)
        pill_w = min(self.width() - 40, fm.horizontalAdvance(text) + 46)
        pill_h = fm.height() + 18
        x = (self.width() - pill_w) // 2
        y = max(12, self.height() - pill_h - 24)
        rect = QRectF(x, y, pill_w, pill_h)

        painter.setPen(QPen(QColor(88, 188, 128, 175), 1.2))
        painter.setBrush(QColor(18, 18, 20, 198))
        painter.drawRoundedRect(rect, pill_h * 0.5, pill_h * 0.5)

        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(88, 188, 128, 235))
        painter.drawEllipse(QPointF(x + 16, y + pill_h * 0.5), 4.0, 4.0)

        painter.setPen(QColor(225, 222, 214))
        painter.drawText(
            QRect(x + 28, y, pill_w - 36, pill_h),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            text,
        )

    def _paint_silent_card(self, painter: QPainter) -> None:
        mode = str(self._meta.get("mode") or "act")
        accent, mode_label = self._mode_colors(mode)

        target = self._meta.get("target")
        if isinstance(target, dict) and mode in ("act", "navigate", "confirm"):
            self._paint_target_highlight(painter, target, accent)

        if self._silent_idle_pill or mode == "ready":
            self._paint_idle_pill(painter)
            return

        primary = str(self._meta.get("primary") or self._visible_text)
        context = str(self._meta.get("context") or "")
        alternatives = [str(a) for a in (self._meta.get("alternatives") or []) if str(a).strip()][:2]
        hint = str(
            self._meta.get("hint")
            or "Long blink: Yes  ·  Head L: Next  ·  Head R: Navigate  ·  Head U/D: Scroll"
        )

        card_w = min(OVERLAY_WIDTH, max(360, self.width() - 48))
        inner_w = card_w - (OVERLAY_PAD_X * 2)

        eyebrow_fm = QFontMetrics(self._eyebrow_font)
        primary_fm = QFontMetrics(self._primary_font)
        alt_fm = QFontMetrics(self._alt_font)
        hint_fm = QFontMetrics(self._hint_font)

        eyebrow_h = eyebrow_fm.height()
        primary_bounds = primary_fm.boundingRect(
            QRect(0, 0, inner_w, 160),
            Qt.TextFlag.TextWordWrap,
            primary,
        )
        alt_line = f"Next (Head L):  {'  ·  '.join(alternatives)}" if alternatives else ""
        alt_h = alt_fm.height() + 6 if alt_line else 0
        hint_h = hint_fm.height() + 8

        card_h = max(
            98,
            min(
                240,
                OVERLAY_PAD_Y * 2 + eyebrow_h + 8 + primary_bounds.height() + alt_h + 10 + hint_h,
            ),
        )
        x = (self.width() - card_w) // 2
        y = max(16, self.height() - card_h - OVERLAY_MARGIN)
        card_rect = QRectF(x, y, card_w, card_h)

        painter.setPen(QPen(accent, 1.8))
        painter.setBrush(QColor(18, 18, 20, 238))
        painter.drawRoundedRect(card_rect.adjusted(0.5, 0.5, -0.5, -0.5), 10.0, 10.0)

        # Row 1: status dot + mode badge (left) and active app/tab context (right)
        row_y = y + OVERLAY_PAD_Y
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(accent)
        painter.drawEllipse(QPointF(x + OVERLAY_PAD_X + 5, row_y + eyebrow_h * 0.5), 4.5, 4.5)

        painter.setFont(self._eyebrow_font)
        painter.setPen(accent)
        painter.drawText(
            QRect(x + OVERLAY_PAD_X + 16, row_y, inner_w // 2, eyebrow_h + 2),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            mode_label,
        )
        if context:
            painter.setPen(QColor(154, 149, 140))
            painter.drawText(
                QRect(x + OVERLAY_PAD_X + inner_w // 2, row_y, inner_w // 2, eyebrow_h + 2),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                context,
            )

        # Row 2: primary action title
        cur_y = row_y + eyebrow_h + 8
        painter.setFont(self._primary_font)
        painter.setPen(QColor(250, 248, 242))
        painter.drawText(
            QRect(x + OVERLAY_PAD_X, cur_y, inner_w, primary_bounds.height() + 4),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
            primary,
        )
        cur_y += primary_bounds.height() + 6

        # Row 3: optional next-up alternatives preview
        if alt_line:
            painter.setFont(self._alt_font)
            painter.setPen(QColor(182, 177, 168))
            painter.drawText(
                QRect(x + OVERLAY_PAD_X, cur_y, inner_w, alt_fm.height() + 4),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                alt_fm.elidedText(alt_line, Qt.TextElideMode.ElideRight, inner_w),
            )
            cur_y += alt_h

        # Row 4: legend hint
        painter.setFont(self._hint_font)
        painter.setPen(QColor(235, 198, 128) if mode == "confirm" else QColor(156, 151, 142))
        painter.drawText(
            QRect(x + OVERLAY_PAD_X, y + card_h - OVERLAY_PAD_Y - hint_fm.height(), inner_w, hint_fm.height() + 2),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            hint_fm.elidedText(hint, Qt.TextElideMode.ElideRight, inner_w),
        )

    def paintEvent(self, event) -> None:  # noqa: N802
        painter = QPainter(self)
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        painter.fillRect(event.rect(), QColor(0, 0, 0, 0))
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
        if not self._visible_text:
            painter.end()
            return

        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

        if self._source == "silent_blink":
            self._paint_silent_card(painter)
            painter.end()
            return

        # Standard Parakeet live-captions card
        card_w = min(OVERLAY_WIDTH, max(320, self.width() - 48))
        inner_w = card_w - (OVERLAY_PAD_X * 2)
        body_metrics = QFontMetrics(self._body_font)
        eyebrow_metrics = QFontMetrics(self._eyebrow_font)
        body_bounds = body_metrics.boundingRect(
            QRect(0, 0, inner_w, 400),
            Qt.TextFlag.TextWordWrap,
            self._visible_text,
        )
        eyebrow_h = eyebrow_metrics.height()
        card_h = max(86, min(250, OVERLAY_PAD_Y * 2 + eyebrow_h + 8 + body_bounds.height() + 4))

        x = (self.width() - card_w) // 2
        y = max(16, self.height() - card_h - OVERLAY_MARGIN)
        card_rect = QRectF(x, y, card_w, card_h)

        painter.setPen(QPen(QColor(99, 73, 54, 235), 1.5))
        painter.setBrush(QColor(20, 20, 20, 224))
        painter.drawRoundedRect(card_rect.adjusted(0.5, 0.5, -0.5, -0.5), 8.0, 8.0)

        painter.setFont(self._eyebrow_font)
        painter.setPen(QColor(146, 143, 135))
        painter.drawText(
            QRect(x + OVERLAY_PAD_X, y + OVERLAY_PAD_Y, inner_w, eyebrow_h + 4),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            "LIVE CAPTIONS",
        )
        painter.setFont(self._body_font)
        painter.setPen(QColor(239, 237, 229))
        painter.drawText(
            QRect(
                x + OVERLAY_PAD_X,
                y + OVERLAY_PAD_Y + eyebrow_h + 8,
                inner_w,
                card_h - (OVERLAY_PAD_Y * 2 + eyebrow_h + 8),
            ),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap,
            self._visible_text,
        )
        painter.end()

    def _check_parent(self) -> None:
        if self.parent_pid is not None and not _alive(self.parent_pid):
            QApplication.instance().quit()

    def closeEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        self._watchdog.stop()
        super().closeEvent(event)


class TranscriptOverlayController:
    """Own the overlay child process; the daemon writes the transcript file."""

    def __init__(
        self,
        *,
        paths: AppPaths | None = None,
        python: str | None = None,
    ) -> None:
        self.paths = paths or current_paths()
        self.python = python or sys.executable
        self._proc: subprocess.Popen[bytes] | None = None
        self._log: object | None = None
        self._error = ""

    @staticmethod
    def availability(env: dict[str, str] | None = None) -> tuple[bool, str]:
        environ = os.environ if env is None else env
        if sys.platform != "linux":
            return False, "The transcript overlay is currently Linux-only."
        if not environ.get("DISPLAY"):
            return False, "No X11/XWayland display; use the in-app transcript."
        return True, ""

    @classmethod
    def is_any_running(cls, paths: AppPaths | None = None) -> bool:
        resolved = paths or current_paths()
        return _read_live_pid(_pidfile_path(resolved)) is not None

    @property
    def running(self) -> bool:
        return self._proc is not None and self._proc.poll() is None

    @property
    def error(self) -> str:
        return self._error

    def start(self) -> bool:
        if self.running:
            return True
        ok, reason = self.availability()
        if not ok:
            self._error = reason
            return False
        self.paths.ensure_directories()
        log_path = self.paths.logs_dir / "transcript-overlay.log"
        pidfile = _pidfile_path(self.paths)
        try:
            log = log_path.open("ab")
            self._log = log
            env = dict(os.environ)
            env["QT_QPA_PLATFORM"] = "xcb"
            command = [
                self.python,
                "-m",
                "keyless.ui.transcript_overlay",
                "--parent-pid",
                str(os.getpid()),
                "--path",
                str(self.paths.transcript_path),
                "--pidfile",
                str(pidfile),
            ]
            self._proc = subprocess.Popen(
                command,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
                start_new_session=True,
            )
        except OSError as exc:
            self._error = f"Could not start the transcript overlay: {exc}"
            self._close_log()
            return False
        self._error = ""
        return True

    def stop(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                proc.kill()
        self._close_log()

    def refresh(self) -> bool:
        if self._proc is not None:
            code = self._proc.poll()
            if code is not None:
                self._proc = None
                self._close_log()
                self._error = (
                    f"Transcript overlay exited with code {code}. "
                    f"See {self.paths.logs_dir / 'transcript-overlay.log'}."
                )
        return self.running

    def _close_log(self) -> None:
        if self._log is not None:
            try:
                self._log.close()  # type: ignore[attr-defined]
            except Exception:
                pass
            self._log = None

    def __del__(self) -> None:
        try:
            self.stop()
        except Exception:
            pass


def _parse(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Keyless transcript overlay")
    parser.add_argument("--path", default=None)
    parser.add_argument("--parent-pid", type=int, default=None)
    parser.add_argument("--pidfile", default=None)
    parser.add_argument("--duration", type=float, default=None)
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = _parse(argv)
    pidfile = Path(args.pidfile) if args.pidfile else _pidfile_path(current_paths())
    try:
        pidfile.parent.mkdir(parents=True, exist_ok=True)
        pidfile.write_text(str(os.getpid()))
    except OSError:
        pidfile = None

    QApplication.setApplicationName("Keyless HUD")
    app = QApplication([sys.argv[0]])
    screens = QGuiApplication.screens()
    if not screens:
        return 1

    transcript_path = args.path or current_paths().transcript_path
    overlays = [
        TranscriptOverlay(transcript_path, screen=screen, parent_pid=args.parent_pid)
        for screen in screens
    ]
    for overlay in overlays:
        overlay.show()
        overlay.raise_()

    if args.duration is not None:
        QTimer.singleShot(max(0, int(args.duration * 1000)), app.quit)

    try:
        return app.exec()
    finally:
        for overlay in overlays:
            overlay.close()
        if pidfile is not None:
            try:
                if pidfile.exists() and pidfile.read_text().strip() == str(os.getpid()):
                    pidfile.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    raise SystemExit(main())
