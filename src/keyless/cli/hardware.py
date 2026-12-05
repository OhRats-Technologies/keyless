"""Hardware diagnostics: camera bindings, dual-camera preview, and capture stats."""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import TYPE_CHECKING

import typer
from rich.table import Table

from keyless.cli.output import console

if TYPE_CHECKING:
    import numpy as np

    from keyless.vision.landmarks import CameraObservation


def _draw_overlay(
    frame: np.ndarray,
    obs: CameraObservation | None,
    label: str,
    fps: float,
    skew_ms: float,
) -> np.ndarray:
    import cv2

    out = frame.copy()
    luma = float(frame.mean())
    cv2.putText(
        out,
        f"{label} | {fps:.1f} fps | luma {luma:.0f} | skew {skew_ms:.1f} ms",
        (16, 32),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.70,
        (80, 255, 120) if obs is not None else (80, 140, 255),
        2,
        cv2.LINE_AA,
    )
    if obs is None:
        cv2.putText(
            out,
            "NO FACE DETECTED",
            (16, 68),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            (80, 80, 255),
            2,
            cv2.LINE_AA,
        )
        return out

    for pt in obs.eye_corners_px:
        cv2.circle(out, pt, 3, (255, 220, 0), -1, cv2.LINE_AA)
    cv2.circle(out, obs.iris_a_px, 4, (0, 255, 120), -1, cv2.LINE_AA)
    cv2.circle(out, obs.iris_b_px, 4, (0, 255, 120), -1, cv2.LINE_AA)
    cv2.circle(out, obs.nose_px, 5, (0, 165, 255), -1, cv2.LINE_AA)

    cv2.putText(
        out,
        f"irisA=({obs.iris_a_dx:+.2f},{obs.iris_a_dy:+.2f}) "
        f"irisB=({obs.iris_b_dx:+.2f},{obs.iris_b_dy:+.2f}) "
        f"yaw={obs.yaw:+.2f} blink={obs.max_blink:.2f}",
        (16, 68),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.55,
        (240, 240, 240),
        1,
        cv2.LINE_AA,
    )
    return out


def check_system() -> None:
    """Inspect deterministic /dev/v4l/by-id/ cameras, /dev/uinput access, and Mutter layout."""
    from keyless.config import AppConfig
    from keyless.platform.linux.cameras import discover_v4l_by_id
    from keyless.platform.router import get_display_layout

    cfg = AppConfig.load()
    layout = get_display_layout()
    by_ids = discover_v4l_by_id()

    console.print("[bold]Detected /dev/v4l/by-id/ capture devices:[/bold]")
    for dev in by_ids:
        console.print(f"  • {dev} -> {os.path.realpath(dev)}")
    if not by_ids:
        console.print("  [red]No /dev/v4l/by-id/*-video-index0 devices found.[/red]")

    table = Table(title="Configured Camera Bindings")
    table.add_column("Slot")
    table.add_column("By-ID Path")
    table.add_column("Status")
    for slot, path in [("Camera 1", cfg.cam1_by_id), ("Camera 2", cfg.cam2_by_id)]:
        exists = Path(path).exists()
        status = f"[green]OK ({os.path.realpath(path)})[/green]" if exists else "[red]MISSING[/red]"
        table.add_row(slot, path, status)
    console.print(table)

    mon_table = Table(title=f"GNOME Mutter Layout (Total {layout.total_width}x{layout.total_height})")
    mon_table.add_column("Connector")
    mon_table.add_column("Origin")
    mon_table.add_column("Logical Size")
    mon_table.add_column("Scale")
    mon_table.add_column("Primary")
    for m in layout.monitors:
        mon_table.add_row(
            m.connector,
            f"({m.x}, {m.y})",
            f"{m.width}x{m.height}",
            f"{m.scale:.2f}",
            "yes" if m.is_primary else "no",
        )
    console.print(mon_table)

    uinput_ok = os.access("/dev/uinput", os.W_OK)
    if uinput_ok:
        console.print("[green]/dev/uinput is writable.[/green]")
    else:
        console.print(
            "[yellow]/dev/uinput is not writable by current user. "
            "Run `sudo ./scripts/setup_uinput_udev.sh` before `keyless run`.[/yellow]"
        )


def test_cams(
    exp1: int | None = typer.Option(None, help="Camera 1 manual exposure"),
    gain1: int | None = typer.Option(None, help="Camera 1 sensor gain (0-255)"),
    exp2: int | None = typer.Option(None, help="Camera 2 manual exposure"),
    gain2: int | None = typer.Option(None, help="Camera 2 sensor gain (16-255)"),
    headless: bool = typer.Option(False, help="Run without opening a GUI preview window"),
    seconds: float = typer.Option(0.0, help="Auto-stop after N seconds (0 = until 'q'/ESC)"),
) -> None:
    """Verify locked 30Hz dual-camera MJPG capture and MediaPipe iris/head landmarks."""
    import cv2
    import numpy as np

    from keyless.config import AppConfig
    from keyless.platform.router import resolve_camera_config
    from keyless.vision.stereo_capture import StereoCapture

    cfg = AppConfig.load()
    if exp1 is not None:
        cfg.cam1_exposure = exp1
    if gain1 is not None:
        cfg.cam1_gain = gain1
    if exp2 is not None:
        cfg.cam2_exposure = exp2
    if gain2 is not None:
        cfg.cam2_gain = gain2

    cfg.camera_mode, cfg.cam1_by_id, cfg.cam2_by_id = resolve_camera_config(
        cfg.camera_mode, cfg.cam1_by_id, cfg.cam2_by_id
    )
    try:
        with StereoCapture(
            cam1_by_id=cfg.cam1_by_id,
            cam2_by_id=cfg.cam2_by_id or None,
            mono=cfg.camera_mode == "mono",
            width=cfg.frame_width,
            height=cfg.frame_height,
            fps=cfg.fps,
            cam1_exposure=cfg.cam1_exposure,
            cam1_gain=cfg.cam1_gain,
            cam2_exposure=cfg.cam2_exposure,
            cam2_gain=cfg.cam2_gain,
            extract_landmarks=True,
            use_gpu=cfg.use_gpu,
            keep_images=True,
            auto_exposure=getattr(cfg, "cam_auto_exposure", True),
        ) as stereo:
            # Wait briefly for initial frames so delegates initialize before printing
            stereo.read_pair(timeout_s=2.0)
            for idx, (rep, delg) in enumerate(zip(stereo.reports, stereo.delegates), start=1):
                if stereo.mono and idx == 2:
                    continue
                console.print(
                    f"[cyan]Cam{idx}[/cyan] [{delg}] {rep.resolved_dev} ({rep.fourcc} {rep.width}x{rep.height} "
                    f"@ {rep.fps:.1f}fps) | locked={rep.applied} | unsupported={rep.unsupported}"
                )
            console.print(f"[cyan]Camera mode:[/cyan] {cfg.camera_mode}")

            start_t = time.monotonic()
            last_seq1 = -1
            last_seq2 = -1
            frames_checked = 0
            faces_cam1 = 0
            faces_cam2 = 0
            last_fps1 = 0.0
            last_fps2 = 0.0
            last_luma1 = 0.0
            last_luma2 = 0.0

            while True:
                if seconds > 0 and (time.monotonic() - start_t) >= seconds:
                    break
                pair = stereo.read_pair(timeout_s=1.0)
                if pair is None or pair.cam1.image is None or pair.cam2.image is None:
                    continue
                if pair.cam1.seq == last_seq1 and pair.cam2.seq == last_seq2:
                    time.sleep(0.004)
                    continue
                last_seq1 = pair.cam1.seq
                last_seq2 = pair.cam2.seq
                frames_checked += 1
                last_fps1 = pair.cam1.measured_fps
                last_fps2 = pair.cam2.measured_fps
                last_luma1 = float(pair.cam1.image.mean())
                last_luma2 = float(pair.cam2.image.mean())

                obs1 = pair.cam1.observation
                obs2 = pair.cam2.observation
                if obs1 is not None:
                    faces_cam1 += 1
                if obs2 is not None:
                    faces_cam2 += 1

                if not headless:
                    v1 = _draw_overlay(
                        pair.cam1.image, obs1, "Camera 1", pair.cam1.measured_fps, pair.skew_ms
                    )
                    v2 = _draw_overlay(
                        pair.cam2.image, obs2, "Camera 2", pair.cam2.measured_fps, pair.skew_ms
                    )
                    v1_s = cv2.resize(v1, (800, 450))
                    v2_s = cv2.resize(v2, (800, 450))
                    combined = np.hstack([v1_s, v2_s])
                    cv2.imshow("Keyless Dual-Cam Diagnostic (q/ESC to quit)", combined)
                    key = cv2.waitKey(1) & 0xFF
                    if key in (27, ord("q")):
                        break

            if cfg.camera_mode == "mono":
                console.print(
                    f"Checked {frames_checked} frames in mono mode | "
                    f"fps={last_fps1:.2f} | luma={last_luma1:.1f} | "
                    f"faces={faces_cam1}/{frames_checked}"
                )
            else:
                console.print(
                    f"Checked {frames_checked} paired frames | "
                    f"measured fps: camera1={last_fps1:.2f}, camera2={last_fps2:.2f} | "
                    f"luma: camera1={last_luma1:.1f}, camera2={last_luma2:.1f} | "
                    f"faces: camera1={faces_cam1}/{frames_checked}, camera2={faces_cam2}/{frames_checked}"
                )
    finally:
        if not headless:
            cv2.destroyAllWindows()


def register(app: typer.Typer) -> None:
    app.command("check-system")(check_system)
    app.command("test-cams")(test_cams)
