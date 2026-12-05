# Tasks

- [ ] Benchmark the Playwright `VoiceBrowserAgent` on the fixed task set (baseline).
- [x] Extend `bridge_protocol.py` and `extension/src/protocol.ts` together: snapshot, read_text, find, screenshot, scroll_to, select_option, set_checked, press_key, drag, navigate, back, forward, reload, wait_for, optional `tab_id`.
- [x] Typed outcome and effect on every response; no free-text errors.
- [x] Extension: ref registry with explicit invalidation; frames and shadow DOM.
- [ ] `BrowserSurface` protocol; bridge and Playwright implementations; tool list generates the planner schema.
- [x] Remove `ask_confirm`; run log + stop (idempotent) on the bridge path.
- [x] Agent status in the native desktop HUD (assistant.json), not in the page; no in-page UI.
- [ ] Desktop tool family (AX press, focus window, keyboard) in the same agent.
- [x] Popup shows current agent step; cancel from popup.
- [x] Architecture test still green (module size, layering); keep allowlists empty.
- [ ] Verify end to end: restart with `scripts/dev-restart.sh`, load the extension in Chrome, run the task set by voice, compare to baseline, check popup in dark and light by screenshot.
