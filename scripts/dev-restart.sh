#!/usr/bin/env bash
# Restart the dev daemon on :8766 from the checkout this script lives in, and
# kill every other Keyless engine so exactly one is listening to the mic.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PY="${KEYLESS_PY:-/Users/fern/Projects/OhRats-Technologies/keyless/.venv/bin/python}"
PORT="${1:-8766}"
LOG="/tmp/keyless-serve-$PORT.log"

lsof -ti "tcp:$PORT" -sTCP:LISTEN | xargs kill 2>/dev/null || true
pkill -f 'keyless.main run' 2>/dev/null || true
pkill -f 'Keyless.app/Contents/MacOS/keyless-launcher' 2>/dev/null || true
for _ in $(seq 1 30); do
  lsof -ti "tcp:$PORT" -sTCP:LISTEN >/dev/null 2>&1 || pgrep -f 'keyless.main run' >/dev/null || break
  sleep 0.2
done
pkill -9 -f 'keyless.main run' 2>/dev/null || true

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
