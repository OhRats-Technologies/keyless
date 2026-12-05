"""Dev: run one browser-agent goal against the connected extension, no voice needed.
usage: .venv/bin/python scripts/browser_goal.py "open example.com and read the heading"
Owns ws://127.0.0.1:8765 for the run, so stop voice first (POST /v1/pause)."""
import asyncio, sys, time

from keyless.browser.bridge import BrowserBridge
from keyless.config import AppConfig
from keyless.daemon.components import create_browser_runtime

goal = " ".join(sys.argv[1:]) or "scroll down a little"
cfg = AppConfig.load()
bridge = BrowserBridge(port=cfg.firefox_bridge_port)
if not bridge.start():
    sys.exit(f"port {bridge.port} busy: pause voice (curl -X POST 127.0.0.1:8766/v1/pause)")
for _ in range(100):
    if bridge.is_connected:
        break
    time.sleep(0.1)
else:
    sys.exit("extension not connected: run scripts/dev-extension.sh")
from keyless.models.providers.selection import resolve_text_role
text = resolve_text_role(cfg)
if text.reasons:
    print("text llm:", *text.reasons)
runtime = create_browser_runtime(cfg, text_provider=text.provider, vision_provider=text.provider, speak=None, bridge=bridge)
agent = runtime.agent
async def go() -> None:
    await asyncio.wrap_future(asyncio.run_coroutine_threadsafe(agent.run_goal(goal), runtime._loop))
asyncio.run(go())
for step in agent._steps:
    print(step)
runtime.shutdown(); bridge.stop()
