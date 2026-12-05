#!/usr/bin/env bash
# Typecheck extension/src and bundle extension/background.js + extension/content_script.js.
# Both chrome_ext/ and firefox_ext/ symlink these canonical built bundles.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
EXT="$ROOT/extension"

command -v bun >/dev/null 2>&1 || {
  echo "build-extension: bun is required to build the browser extension (https://bun.sh)" >&2
  exit 1
}

cd "$EXT"
bunx tsc --noEmit -p tsconfig.json
bun build ./src/background.ts --outfile ./background.js --target browser --format iife
bun build ./src/content_script.ts --outfile ./content_script.js --target browser --format iife
