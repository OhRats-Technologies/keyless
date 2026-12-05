#!/bin/sh
# Fast local installer for a cloned Keyless repository (Linux and macOS).
# Installs an editable (or wheel) environment in .venv and wires ~/.local/bin/keyless
# plus the Linux desktop entry or macOS ~/Applications/Keyless.app bundle.
set -eu

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OS_NAME="$(uname -s)"
BIN_DIR="${KEYLESS_BIN_DIR:-${HOME}/.local/bin}"
DATA_HOME="${XDG_DATA_HOME:-${HOME}/.local/share}"
DESKTOP_DIR="${DATA_HOME}/applications"
ICON_DIR="${DATA_HOME}/icons/hicolor"
APP_BUNDLE="${KEYLESS_APP_BUNDLE:-${HOME}/Applications/Keyless.app}"
VENV_DIR="${KEYLESS_VENV_DIR:-${REPO_ROOT}/.venv}"

EDITABLE=1
OPEN_AFTER=0
SKIP_SYNC=0

for arg in "$@"; do
  case "$arg" in
    --no-editable|--wheel) EDITABLE=0 ;;
    --editable) EDITABLE=1 ;;
    --open) OPEN_AFTER=1 ;;
    --skip-sync) SKIP_SYNC=1 ;;
    -h|--help)
      cat <<'EOF'
Usage: ./scripts/install.sh [--editable | --wheel] [--open] [--skip-sync]

Installs Keyless locally from this repository into ~/.local/bin and
your desktop application menu.

Options:
  --editable   Install in editable mode (default; repo edits apply immediately)
  --wheel      Install as a standard wheel into .venv
  --open       Launch the Keyless UI after installing
  --skip-sync  Skip uv sync (reuse an already-prepared .venv)
EOF
      exit 0
      ;;
    *)
      echo "Unknown option: $arg" >&2
      exit 1
      ;;
  esac
done

PATH="${HOME}/.local/bin:${HOME}/.cargo/bin:${PATH}"
export PATH

cd "$REPO_ROOT"

if [ "$SKIP_SYNC" -eq 0 ]; then
  command -v uv >/dev/null 2>&1 || {
    echo "keyless: 'uv' is required (https://docs.astral.sh/uv/)" >&2
    exit 1
  }
  if [ "$EDITABLE" -eq 1 ]; then
    if [ -x "${VENV_DIR}/bin/python" ]; then
      uv pip install --python "${VENV_DIR}/bin/python" --no-deps -e "$REPO_ROOT"
    else
      uv sync --python 3.13
    fi
  else
    if [ ! -x "${VENV_DIR}/bin/python" ]; then
      uv sync --python 3.13 --no-editable
    else
      uv pip install --python "${VENV_DIR}/bin/python" --no-deps --reinstall "$REPO_ROOT"
    fi
  fi
fi

EXEC_PY="${VENV_DIR}/bin/python"
[ -x "$EXEC_PY" ] || {
  echo "keyless: python not found at $EXEC_PY" >&2
  exit 1
}

mkdir -p "$BIN_DIR"

cat > "${BIN_DIR}/keyless" <<EOF
#!/bin/sh
exec "${EXEC_PY}" -m keyless.main "\$@"
EOF
chmod 0755 "${BIN_DIR}/keyless"

install_macos_app() {
  mkdir -p "${APP_BUNDLE}/Contents/MacOS" "${APP_BUNDLE}/Contents/Resources"
  printf 'APPL????' > "${APP_BUNDLE}/Contents/PkgInfo"

  cat > "${APP_BUNDLE}/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDevelopmentRegion</key><string>en</string>
    <key>CFBundleDisplayName</key><string>Keyless</string>
    <key>CFBundleExecutable</key><string>Keyless</string>
    <key>CFBundleIconFile</key><string>AppIcon</string>
    <key>CFBundleIdentifier</key><string>party.ohrats.Keyless</string>
    <key>CFBundleName</key><string>Keyless</string>
    <key>CFBundlePackageType</key><string>APPL</string>
    <key>CFBundleShortVersionString</key><string>0.1.2</string>
    <key>CFBundleVersion</key><string>1</string>
    <key>LSMinimumSystemVersion</key><string>14.0</string>
    <key>LSUIElement</key><true/>
    <key>NSCameraUsageDescription</key><string>Keyless uses the camera for on-device gaze tracking. Video never leaves your Mac.</string>
    <key>NSMicrophoneUsageDescription</key><string>Keyless listens for pop-clicks and voice commands on-device.</string>
    <key>NSSpeechRecognitionUsageDescription</key><string>Keyless shows live captions of what you say on-device.</string>
    <key>NSScreenCaptureDescription</key><string>Keyless captures screen regions to ground "click by name" without sending images off-device.</string>
    <key>NSAccessibilityUsageDescription</key><string>Keyless moves the pointer and reads UI structure to click what you look at.</string>
</dict>
</plist>
PLIST

  if [ -f "${REPO_ROOT}/assets/icon.png" ] && command -v sips >/dev/null 2>&1 && command -v iconutil >/dev/null 2>&1; then
    ICONSET_TMP="$(mktemp -d /tmp/keyless-icon.XXXXXX)"
    ICONSET_DIR="${ICONSET_TMP}/AppIcon.iconset"
    mkdir -p "$ICONSET_DIR"
    for sz in 16 32 128 256 512; do
      sz2=$((sz * 2))
      sips -z "$sz" "$sz" "${REPO_ROOT}/assets/icon.png" --out "${ICONSET_DIR}/icon_${sz}x${sz}.png" >/dev/null 2>&1 || true
      sips -z "$sz2" "$sz2" "${REPO_ROOT}/assets/icon.png" --out "${ICONSET_DIR}/icon_${sz}x${sz}@2x.png" >/dev/null 2>&1 || true
    done
    iconutil -c icns "$ICONSET_DIR" -o "${APP_BUNDLE}/Contents/Resources/AppIcon.icns" 2>/dev/null || true
    rm -rf "$ICONSET_TMP"
  fi

  if command -v cc >/dev/null 2>&1; then
    LAUNCHER_SRC="$(mktemp /tmp/keyless-launcher.XXXXXX.c)"
    cat > "$LAUNCHER_SRC" <<'CSRC'
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

int main(int argc, char **argv) {
    const char *home = getenv("HOME");
    const char *cur_path = getenv("PATH");
    if (home) {
        char new_path[4096];
        snprintf(new_path, sizeof(new_path),
                 "%s/.local/bin:/opt/homebrew/bin:/usr/local/bin:%s",
                 home, cur_path ? cur_path : "/usr/bin:/bin:/usr/sbin:/sbin");
        setenv("PATH", new_path, 1);

        if (!isatty(STDERR_FILENO)) {
            char log_dir[1024];
            char log_path[1024];
            snprintf(log_dir, sizeof(log_dir), "%s/Library/Logs/Keyless", home);
            mkdir(log_dir, 0755);
            snprintf(log_path, sizeof(log_path), "%s/ui.log", log_dir);
            int fd = open(log_path, O_WRONLY | O_CREAT | O_APPEND, 0644);
            if (fd >= 0) {
                dup2(fd, STDOUT_FILENO);
                dup2(fd, STDERR_FILENO);
                if (fd > STDERR_FILENO) close(fd);
            }
        }
    }

    char **args = calloc((size_t)(argc + 5), sizeof(char *));
    if (!args) return 1;
    int n = 0;
    args[n++] = (char *)KEYLESS_PYTHON;
    args[n++] = "-m";
    args[n++] = "keyless.main";
    args[n++] = "ui";
    for (int i = 1; i < argc; i++) {
        if (strncmp(argv[i], "-psn_", 5) == 0) continue;
        args[n++] = argv[i];
    }
    args[n] = NULL;
    execv(KEYLESS_PYTHON, args);
    perror("execv keyless");
    return 127;
}
CSRC
    cc -O2 -Wall -DKEYLESS_PYTHON="\"${EXEC_PY}\"" "$LAUNCHER_SRC" -o "${APP_BUNDLE}/Contents/MacOS/Keyless"
    rm -f "$LAUNCHER_SRC"
  else
    cat > "${APP_BUNDLE}/Contents/MacOS/Keyless" <<EOF
#!/bin/sh
export PATH="\${HOME}/.local/bin:/opt/homebrew/bin:/usr/local/bin:\${PATH}"
exec "${EXEC_PY}" -m keyless.main ui "\$@"
EOF
    chmod 0755 "${APP_BUNDLE}/Contents/MacOS/Keyless"
  fi

  TEAM_OU="W9C4V23252"
  SIGN_ID="$(security find-identity -v -p codesigning 2>/dev/null \
    | sed -n 's/.*"\(Developer ID Application:.*\)"/\1/p' \
    | grep -F "($TEAM_OU)" | head -n 1 || true)"
  if [ -n "$SIGN_ID" ]; then
    if ! codesign --force --sign "$SIGN_ID" --timestamp "$APP_BUNDLE" 2>/dev/null; then
      codesign --force --sign "$SIGN_ID" "$APP_BUNDLE"
    fi
    echo "Signed ${APP_BUNDLE} with ${SIGN_ID}"
  else
    echo "warning: no Developer ID Application (${TEAM_OU}) in keychain; falling back to ad-hoc." >&2
    codesign --force --sign - "$APP_BUNDLE"
  fi
  touch "$APP_BUNDLE"
}

if [ "$OS_NAME" = "Darwin" ]; then
  install_macos_app
  echo "Installed Keyless -> ${BIN_DIR}/keyless"
  echo "macOS app bundle  -> ${APP_BUNDLE}"
else
  mkdir -p "$DESKTOP_DIR" "${ICON_DIR}/scalable/apps" "${ICON_DIR}/256x256/apps"

  cat > "${DESKTOP_DIR}/keyless.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Keyless
Comment=Gaze and voice control
Exec=${BIN_DIR}/keyless ui
Icon=keyless
Terminal=false
Categories=Utility;Accessibility;
EOF

  cp "${REPO_ROOT}/packaging/linux/keyless.svg" "${ICON_DIR}/scalable/apps/keyless.svg"
  cp "${REPO_ROOT}/packaging/linux/keyless.png" "${ICON_DIR}/256x256/apps/keyless.png"

  if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database -q "$DESKTOP_DIR" 2>/dev/null || true
  fi
  if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q "$ICON_DIR" 2>/dev/null || true
  fi

  echo "Installed Keyless -> ${BIN_DIR}/keyless"
  echo "Desktop entry -> ${DESKTOP_DIR}/keyless.desktop"
fi

if [ "$OPEN_AFTER" -eq 1 ]; then
  pkill -f "keyless\.(main|ui)" 2>/dev/null || true
  if [ "$OS_NAME" = "Darwin" ]; then
    pkill -f "${APP_BUNDLE}/Contents/MacOS/Keyless" 2>/dev/null || true
    # Wait up to 3s for the macOS tray timer (1s tick) to finish clean shutdown.
    i=0
    while [ "$i" -lt 15 ]; do
      if ! pgrep -f "keyless\.main (ui|serve)" >/dev/null 2>&1; then
        break
      fi
      sleep 0.2
      i=$((i + 1))
    done
    open "$APP_BUNDLE"
    echo "Launched ${APP_BUNDLE}"
  else
    sleep 0.4
    nohup "${BIN_DIR}/keyless" ui >/tmp/keyless-ui.log 2>&1 &
    echo "Launched Keyless UI (PID $!)"
  fi
fi
