# Tasks

- [x] Run empirical baseline benchmarks on `fermac` (LM Studio `LFM3-VL-2B` vs `mlx-vlm` `LiquidAI/d1-2B-MLX-8bit` on 40-case voice gate, 1280x800 UI, and 24-sample real macOS `ScreenSpot-Pro`).
- [x] Phase 1: Implement `src/keyless/platform/macos/accessibility.py` (`MacOSDesktopAccessibilityBridge`) using `AXUIElement` + `NSWorkspace`.
- [x] Phase 1: Wire `MacOSDesktopAccessibilityBridge` into `src/keyless/daemon/components.py` (`desktop_bridge()`) and `src/keyless/gaze/live.py`.
- [x] Phase 1: Add unit tests (`tests/unit/test_macos_accessibility.py`) and verify live end-to-end on macOS (`scan_active_window()` on real frontmost app).
- [x] Phase 2: Implement `src/keyless/models/providers/d1_mlx.py` (or worker) exposing `d1-2B` System-1 chatter gate, intent classification, and native-crop `box` grounding.
- [x] Phase 2: Build held-out macOS eval harness (`eval/keyless_bench`) combining real Parakeet transcripts + macOS screenshots + AX dumps and verify FAR < 1% and >= 90% labeled grounding.
- [x] Phase 3: Disable legacy Firefox DOM bridge / Playwright persistent profile by default (opt-in) and route macOS app focus natively via NSWorkspace/`open -a` / Playwright persistent profile once AX + `d1-2B` clears all gates.
