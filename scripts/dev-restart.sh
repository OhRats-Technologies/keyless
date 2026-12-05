#!/usr/bin/env bash
# Restart the dev daemon on :8766 from the checkout this script lives in, and
# kill every other Keyless engine so exactly one is listening to the mic.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${KEYLESS_PY:-/Users/fern/Projects/OhRats-Technologies/keyless/.venv/bin/python}"
PORT="${1:-8766}"
LOG="/tmp/keyless-serve-$PORT.log"

# Rebuild the web UI first: a failed build must leave the running server alone.
export PATH="$HOME/.bun/bin:$PATH"
WEB_OUT="$ROOT/src/keyless/web/static/app.js"
if [[ ! -f "$WEB_OUT" ]] || [[ -n "$(find "$ROOT/src/keyless/web/ts" -name '*.ts' -newer "$WEB_OUT" -print -quit)" ]]; then
  "$ROOT/scripts/build-web.sh" >/dev/null
fi
EXT_OUT="$ROOT/extension/content_script.js"
if [[ ! -f "$EXT_OUT" ]] || [[ -n "$(find "$ROOT/extension/src" -name '*.ts' -newer "$EXT_OUT" -print -quit)" ]]; then
  "$ROOT/scripts/build-extension.sh" >/dev/null
fi

# Engines belonging to this port's server, plus orphans (parent gone); other ports' daemons are left alone.
OLD="$(lsof -ti "tcp:$PORT" -sTCP:LISTEN || true)"
engines() { ps -ax -o pid=,ppid=,command= | awk -v old="$OLD" '/keyless.main run/ && !/awk/ && ($2 == 1 || (old != "" && $2 == old)) {print $1}'; }
VICTIMS="$(engines)"
[[ -n "$OLD" ]] && kill $OLD 2>/dev/null || true
[[ "$PORT" == 8766 ]] && pkill -f 'Keyless.app/Contents/MacOS/keyless-launcher' 2>/dev/null || true
[[ -n "$VICTIMS" ]] && kill $VICTIMS 2>/dev/null || true
for _ in $(seq 1 30); do
  lsof -ti "tcp:$PORT" -sTCP:LISTEN >/dev/null 2>&1 || break
  sleep 0.2
done
[[ -n "$VICTIMS" ]] && kill -9 $VICTIMS 2>/dev/null || true

cd "$ROOT"
if [[ "$(uname)" == Darwin ]]; then
  # Run inside Keyless.app so macOS can show the Camera/Microphone prompt for "Keyless".
  : >"$LOG"
  PYTHONPATH="$ROOT/src" "$PY" -m keyless.platform.macos.app_bundle "$PORT" "$LOG"
else
  PYTHONPATH="$ROOT/src" nohup "$PY" -m keyless.cli serve --port "$PORT" >"$LOG" 2>&1 &
fi
for _ in $(seq 1 50); do
  curl -sf "http://127.0.0.1:$PORT/v1/status" >/dev/null && break
  sleep 0.2
done
curl -sf "http://127.0.0.1:$PORT/v1/status" >/dev/null || { tail -20 "$LOG"; exit 1; }
echo "keyless serving $ROOT on http://127.0.0.1:$PORT (log $LOG)"
