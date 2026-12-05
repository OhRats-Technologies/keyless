#!/usr/bin/env bash
# Build the extension, then (re)load it into a dedicated dev Chrome and refresh open pages.
#   scripts/dev-extension.sh [url]   # first run launches Chrome; later runs hot-reload in place
# Own profile (~/.cache/keyless-chrome) + CDP port 9333; your real Chrome is untouched.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
PORT=9333
PROFILE="$HOME/.cache/keyless-chrome"
CHROME="/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
URL="${1:-http://127.0.0.1:8766}"

"$ROOT/scripts/build-extension.sh" >/dev/null
alive() { curl -sf "http://127.0.0.1:$PORT/json/version" >/dev/null; }

if ! alive; then
  mkdir -p "$PROFILE"
  nohup "$CHROME" --user-data-dir="$PROFILE" --remote-debugging-port=$PORT \
    --remote-allow-origins='*' --enable-unsafe-extension-debugging \
    --no-first-run --no-default-browser-check "$URL" >/tmp/keyless-chrome.log 2>&1 &
  for _ in $(seq 1 60); do alive && break; sleep 0.2; done
  alive || { echo "dev chrome did not start" >&2; exit 1; }
  sleep 1.5
fi

"$ROOT/.venv/bin/python" - "$PORT" "$ROOT/chrome_ext" "$PROFILE/.ext_id" <<'PY'
import asyncio, json, pathlib, sys, urllib.request, websockets
port, path, idfile = sys.argv[1], sys.argv[2], pathlib.Path(sys.argv[3])
async def main():
    v = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json/version"))
    async with websockets.connect(v["webSocketDebuggerUrl"], max_size=None) as ws:
        n = 0
        async def call(method, params, sid=None):
            nonlocal n; n += 1
            msg = {"id": n, "method": method, "params": params}
            if sid: msg["sessionId"] = sid
            await ws.send(json.dumps(msg))
            while True:
                r = json.loads(await asyncio.wait_for(ws.recv(), 8))
                if r.get("id") == n: return r
        if idfile.exists():
            await call("Extensions.uninstall", {"id": idfile.read_text().strip()})
        r = await call("Extensions.loadUnpacked", {"path": path})
        if "error" in r: sys.exit(f"load failed: {r['error']}")
        idfile.write_text(r["result"]["id"])
        print("extension loaded:", r["result"]["id"])
        for t in (await call("Target.getTargets", {}))["result"]["targetInfos"]:
            if t["type"] == "page" and t["url"].startswith("http"):
                s = (await call("Target.attachToTarget", {"targetId": t["targetId"], "flatten": True}))["result"]["sessionId"]
                await call("Page.reload", {"ignoreCache": True}, s)
asyncio.run(main())
PY
