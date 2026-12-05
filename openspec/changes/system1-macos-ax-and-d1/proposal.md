# Change: Native macOS AXUIElement Bridge + LiquidAI d1-2B System-1 Routing and Grounding

## Why

Empirical benchmarks on Apple M5 (`fermac`, 2026-12-05) exposed three bottlenecks in the current desktop assistant stack:

1. **No macOS Accessibility Tree:** `desktop_bridge()` returns `UnsupportedAccessibilityBridge("macos")`, forcing every macOS target click to fall back to OCR/contours/VLM.
2. **Generative thinking latency on System-1 routing:** `LFM3-VL-2B-MLX-4bit` through LM Studio takes 1,564-4,597 ms per text intent call (due to default reasoning tokens) and crashes on every vision request inside LM Studio's `mlx_engine` `batched_vision` backend.
3. **Full-screen Retina resolution collapse:** On real high-resolution macOS screenshots (`likaixin/ScreenSpot-Pro`, `macos_common` + `vscode_macos`, N=24, 2560x1600 to 6016x3384), `LiquidAI/d1-2B-MLX-8bit` achieves:
   - Full-screen 1280px single-pass `box`: **16.7%** overall (25.0% text, 8.3% icon) @ **581 ms p50**
   - 2-stage coarse-to-fine zoom: **33.3%** overall (50.0% text, 16.7% icon) @ **901 ms p50**
   - Native-resolution 800x500 gaze crop: **58.3%** overall (**83.3% text**, 33.3% icon) @ **230 ms p50**
   - Clean 1280x800 desktop UI: **14/14 (100.0%)** hit rate with **0.5-1.6 px** center error, **3/3 (100.0%)** absent-target abstention (`found` 0.06-0.23 vs 0.98-1.00).
   - Voice intent + chatter gate (40 cases, 15 casual-speech negatives): **92.0%** intent accuracy, **0.0% False Activation Rate (FAR)** at `noul >= 0.85` (92.0% TPR) @ **87.8 ms p50** with **0 output tokens**.

## AGENTS.md alignment

Serves Next Tasks #3-#4 (Candidate generator recall gate >95% on real sessions) and the core reliability goal (p50 < 300 ms, FAR < 1%, wrong-target click rate < 1%).

## What changes

1. **Phase 1 (macOS AXUIElement Bridge):** Add `src/keyless/platform/macos/accessibility.py` and wire it into `desktop_bridge()` and `gaze/live.py` so macOS gets Tier-0 exact element bounding boxes, roles, `AXPress` invocation, and `focus_window` in < 20 ms without browser extensions or Playwright locks.
2. **Phase 2 (d1-2B System-1 Engine):** Add an optional MLX-backed `d1-2B` decision provider (`LiquidAI/d1-2B-MLX-8bit`, `mlx-vlm >= 0.8.0`) for:
   - Single-pass chatter gate (`noul >= 0.85`) + intent classification + slot extraction (~88 ms, 0 output tokens).
   - Native-resolution crop `box` grounding (~230 ms, calibrated `found` abstention) and AX candidate `choice` disambiguation.
   - Keep `LFM3-VL-2B` (via native `mlx-vlm` or remote provider) strictly for System-2 (`ask`, multi-step planning, shell generation).
3. **Phase 3 (Codebase Simplification):** Once Phase 1 + Phase 2 clear the held-out recall and FAR gates, retire the legacy Firefox DOM WebSocket bridge, Playwright persistent Chrome profile, and OpenCV contour heuristics.

## Out of scope

- Fine-tuning `d1-2B` weights (only considered if zero-shot AX + `d1-2B` fails the >90% labeled-target / >75% icon gate on real macOS sessions).
- Windows support (Linux and macOS only, per `openspec/config.yaml`).
- Merging to `main`.

## Baselines, metrics, and kill criteria

- **Baseline (current macOS):** 0% AX recall (stubbed), 0% LM Studio vision grounding (crashes), 1,564-4,597 ms generative intent latency.
- **Target gates (session-held-out macOS eval + ScreenSpot-Pro macOS):**
  - Chatter False Activation Rate (FAR) < 1% at TPR >= 90%.
  - System-1 voice intent p50 < 150 ms.
  - AX + native-crop `d1-2B` labeled-element grounding >= 90% on real macOS windows.
- **Kill criterion:** If `d1-2B` System-1 increases FAR above 2% or fails to beat deterministic + AX + `LFM3` on held-out macOS sessions, revert to AX + deterministic routing and do not ship `d1-2B` as default.
