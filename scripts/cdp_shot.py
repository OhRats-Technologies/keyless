"""Dev helper: open a URL in the dev Chrome (port 9333), optionally eval JS, save a PNG.
usage: cdp_shot.py URL OUT.png [--js EXPR] [--scheme dark|light] [--size WxH]"""
import argparse, asyncio, base64, json, urllib.request, websockets

async def main(a):
    v = json.load(urllib.request.urlopen("http://127.0.0.1:9333/json/version"))
    async with websockets.connect(v["webSocketDebuggerUrl"], max_size=None) as ws:
        n = 0
        async def call(m, p, sid=None):
            nonlocal n; n += 1
            msg = {"id": n, "method": m, "params": p}
            if sid: msg["sessionId"] = sid
            await ws.send(json.dumps(msg))
            while True:
                r = json.loads(await asyncio.wait_for(ws.recv(), 15))
                if r.get("id") == n: return r
        tid = (await call("Target.createTarget", {"url": "about:blank"}))["result"]["targetId"]
        s = (await call("Target.attachToTarget", {"targetId": tid, "flatten": True}))["result"]["sessionId"]
        w, h = map(int, a.size.split("x"))
        await call("Emulation.setDeviceMetricsOverride", {"width": w, "height": h, "deviceScaleFactor": 2, "mobile": False}, s)
        await call("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-color-scheme", "value": a.scheme}]}, s)
        await call("Page.navigate", {"url": a.url}, s)
        await asyncio.sleep(a.wait)
        if a.js:
            r = await call("Runtime.evaluate", {"expression": a.js, "awaitPromise": True, "returnByValue": True}, s)
            print(json.dumps(r.get("result", r))[:600]); await asyncio.sleep(0.6)
        img = (await call("Page.captureScreenshot", {"format": "png"}, s))["result"]["data"]
        open(a.out, "wb").write(base64.b64decode(img))
        if not a.keep: await call("Target.closeTarget", {"targetId": tid})

p = argparse.ArgumentParser()
p.add_argument("url"); p.add_argument("out"); p.add_argument("--js"); p.add_argument("--scheme", default="dark")
p.add_argument("--size", default="1100x700"); p.add_argument("--wait", type=float, default=1.5); p.add_argument("--keep", action="store_true")
asyncio.run(main(p.parse_args()))
