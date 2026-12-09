"""Click-through transcript & Silent Mode HUD overlay for X11 and XWayland.

Mirrors ``gaze_overlay.py``: creates one always-mapped, click-through transparent
surface per monitor at startup and paints the bottom-center HUD card directly with
QPainter (clearing to transparent when idle). Keeping the surface mapped avoids
GNOME Wayland/XWayland bugs where dynamically hiding/showing unfocused Tool windows
silently drops popups.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

from PySide6.QtCore import QRect, QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QGuiApplication, QPainter, QPen, QScreen
from PySide6.QtWidgets import QApplication, QWidget

from keyless.config.paths import AppPaths, current_paths
from keyless.ipc.transcript import TranscriptState, read_transcript

TRANSCRIPT_TTL_S = 6.0
SILENT_PROPOSAL_TTL_S = 22.0
OVERLAY_WIDTH = 780
OVERLAY_MARGIN = 48
OVERLAY_PAD_X = 22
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
    """Always-mapped click-through monitor overlay that paints a bottom-center HUD card."""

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
        self._eyebrow_text = "Live captions"
        self._accent_color = QColor(99, 73, 54, 235)
        self._eyebrow_font = QFont("Inter", 9, QFont.Weight.DemiBold)
        self._body_font = QFont("Inter", 13, QFont.Weight.Medium)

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
            if initial.age_s <= 12.0:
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
        if state.source == "silent_blink":
            self._eyebrow_text = "SILENT MODE · BLINK & HEAD CONTROL"
            self._current_ttl_s = SILENT_PROPOSAL_TTL_S
            self._accent_color = QColor(201, 91, 43, 240)
        else:
            self._eyebrow_text = "LIVE CAPTIONS"
            self._current_ttl_s = TRANSCRIPT_TTL_S
            self._accent_color = QColor(99, 73, 54, 235)
        self._visible_text = state.text
        self._shown_at = now
        self.raise_()
        self.update()

    def _poll(self) -> None:
        state = read_transcript(self.path)
        now = time.monotonic()
        if state is not None and state.seq > self._last_seq:
            self._last_seq = state.seq
            if state.age_s <= 12.0:
                self._apply_state(state, now)
        if self._visible_text and (now - self._shown_at) > self._current_ttl_s:
            self._visible_text = ""
            self.update()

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

        painter.setPen(QPen(self._accent_color, 1.5))
        painter.setBrush(QColor(18, 18, 20, 232))
        painter.drawRoundedRect(card_rect.adjusted(0.5, 0.5, -0.5, -0.5), 8.0, 8.0)

        painter.setFont(self._eyebrow_font)
        painter.setPen(QColor(178, 173, 164))
        painter.drawText(
            QRect(x + OVERLAY_PAD_X, y + OVERLAY_PAD_Y, inner_w, eyebrow_h + 4),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            self._eyebrow_text,
        )

        painter.setFont(self._body_font)
        painter.setPen(QColor(244, 242, 236))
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
