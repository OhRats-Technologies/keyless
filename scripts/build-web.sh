#!/usr/bin/env bash
# Typecheck src/keyless/web/ts and build it to src/keyless/web/static/app.js.
# The output is committed, so the Python package and the daemon need no bun.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
WEB="$ROOT/src/keyless/web"

command -v bun >/dev/null 2>&1 || {
  echo "build-web: bun is required to build the web UI (https://bun.sh)" >&2
  exit 1
}

cd "$WEB"
bunx tsc --noEmit -p tsconfig.json
bun build ./ts/app.ts --outdir static --target browser --format esm
