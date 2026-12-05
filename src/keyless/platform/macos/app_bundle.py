"""A minimal ``Keyless.app`` so macOS can attribute TCC permissions to Keyless.

A bare Python process cannot show the camera prompt: TCC asks the *responsible*
process for an ``NSCameraUsageDescription`` and silently refuses when it has none.
The bundle's executable is a tiny signed launcher that stays alive as the parent of
``run.sh`` (outside the bundle, so rewriting it never invalidates the signature), so
everything it spawns is attributed to "Keyless" in Privacy & Security.

Using the same bundle identifier (``party.ohrats.Keyless``) and Developer ID
signing identity as the installed ``~/Applications/Keyless.app`` gives both
bundles the same macOS Designated Requirement, so TCC grants apply to both and
System Settings never shows duplicate Keyless rows.
"""

from __future__ import annotations

import hashlib
import os
import plistlib
import re
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

BUNDLE_ID = "party.ohrats.Keyless"
SUPPORT_DIR = Path.home() / "Library" / "Application Support" / "Keyless"
BUNDLE = SUPPORT_DIR / "Keyless.app"
RUN_SCRIPT = SUPPORT_DIR / "run.sh"

_LAUNCHER_C = r"""
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/wait.h>
#include <unistd.h>
extern char **environ;
static pid_t child = 0;
static void forward(int sig) { if (child > 0) kill(child, sig); }
int main(void) {
  const char *home = getenv("HOME");
  if (!home) return 1;
  char script[4096];
  snprintf(script, sizeof script, "%s/Library/Application Support/Keyless/run.sh", home);
  char *argv[] = {"/bin/sh", script, NULL};
  signal(SIGTERM, forward);
  signal(SIGINT, forward);
  signal(SIGHUP, forward);
  if (posix_spawn(&child, "/bin/sh", NULL, NULL, argv, environ) != 0) return 1;
  int status = 0;
  while (waitpid(child, &status, 0) < 0) {}
  return WIFEXITED(status) ? WEXITSTATUS(status) : 1;
}
"""

_INFO = {
    "CFBundleIdentifier": BUNDLE_ID,
    "CFBundleName": "Keyless",
    "CFBundleDisplayName": "Keyless",
    "CFBundleExecutable": "keyless-launcher",
    "CFBundleIconFile": "AppIcon",
    "CFBundlePackageType": "APPL",
    "CFBundleShortVersionString": "0.1",
    "CFBundleVersion": "1",
    "LSUIElement": True,
    "NSAccessibilityUsageDescription": "Keyless moves the pointer and reads UI structure to click what you look at.",
    "NSCameraUsageDescription": "Keyless uses the camera to see where you are looking. Video stays on this Mac.",
    "NSMicrophoneUsageDescription": "Keyless listens for your voice commands.",
    "NSScreenCaptureDescription": "Keyless captures screen regions to ground voice clicks without sending images off-device.",
}


def _signing_identity() -> str:
    """Prefer Developer ID Application, then Apple Development, else ad-hoc."""
    try:
        out = subprocess.run(
            ["security", "find-identity", "-v", "-p", "codesigning"],
            capture_output=True,
            text=True,
            timeout=5.0,
            check=False,
        )
        names = re.findall(r'"([^"]+)"', out.stdout)
        for prefix in ("Developer ID Application:", "Apple Development:"):
            for name in names:
                if name.startswith(prefix):
                    return name
    except Exception:
        pass
    return "-"


def _icon_source() -> Path | None:
    for candidate in (
        Path.home() / "Applications" / "Keyless.app" / "Contents" / "Resources" / "AppIcon.icns",
        Path("/Applications/Keyless.app/Contents/Resources/AppIcon.icns"),
    ):
        if candidate.is_file():
            return candidate
    return None


def _fingerprint(identity: str) -> str:
    payload = _LAUNCHER_C + repr(sorted(_INFO.items())) + identity
    return hashlib.sha256(payload.encode()).hexdigest()[:16]


def ensure_bundle() -> Path:
    """Build and sign the bundle once; rebuilding would reset an ad-hoc TCC grant."""
    identity = _signing_identity()
    stamp = BUNDLE / "Contents" / "Resources" / "fingerprint"
    if stamp.exists() and stamp.read_text() == _fingerprint(identity):
        return BUNDLE
    macos = BUNDLE / "Contents" / "MacOS"
    macos.mkdir(parents=True, exist_ok=True)
    stamp.parent.mkdir(parents=True, exist_ok=True)
    source = SUPPORT_DIR / "launcher.c"
    source.write_text(_LAUNCHER_C)
    subprocess.run(["xcrun", "clang", "-O2", "-o", str(macos / "keyless-launcher"), str(source)], check=True)
    icon = _icon_source()
    if icon is not None:
        shutil.copy2(icon, stamp.parent / "AppIcon.icns")
    with open(BUNDLE / "Contents" / "Info.plist", "wb") as fh:
        plistlib.dump(_INFO, fh)
    stamp.write_text(_fingerprint(identity))
    subprocess.run(
        ["codesign", "--force", "--sign", identity, "--identifier", BUNDLE_ID, str(BUNDLE)],
        check=True,
    )
    return BUNDLE


def write_run_script(argv: list[str], env: dict[str, str], cwd: Path, log: Path) -> None:
    exports = "".join(f"export {k}={shlex.quote(v)}\n" for k, v in sorted(env.items()))
    RUN_SCRIPT.write_text(
        f"#!/bin/sh\n{exports}cd {shlex.quote(str(cwd))}\nexec {shlex.join(argv)} >>{shlex.quote(str(log))} 2>&1\n"
    )


def launch(argv: list[str], *, env: dict[str, str], cwd: Path, log: Path) -> None:
    ensure_bundle()
    write_run_script(argv, env, cwd, log)
    subprocess.run(["/usr/bin/open", "-n", "-g", str(BUNDLE)], check=True)


def main() -> int:
    """``python -m keyless.platform.macos.app_bundle PORT [LOG]``: serve this checkout from the bundle."""
    port = sys.argv[1] if len(sys.argv) > 1 else "8766"
    log = Path(sys.argv[2] if len(sys.argv) > 2 else f"/tmp/keyless-serve-{port}.log")
    root = Path(__file__).resolve().parents[4]
    keep = ("PYTHONPATH", "KEYLESS_HOME", "PATH", "LANG")
    env = {k: os.environ[k] for k in keep if k in os.environ}
    launch([sys.executable, "-m", "keyless.cli", "serve", "--port", port], env=env, cwd=root, log=log)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
