# AGENTS.md — Keyless

**Read this first.** This file is the operating contract for any agent or contributor working in this repo.

## What this is

Keyless is a local-first desktop control product: cameras observe the user, a model maps attention to a target, and voice/pointer actions execute it. It is not a pixel-perfect eye mouse.

## Current branch: consolidated GPU-first trunk (`main` / PR `feat/water-first-class`)

Keyless consolidates the `merged` cross-platform stack (`alt` + `main`) with **OhRats Water** (`https://github.com/OhRats-Technologies/water`) as the first-class local GPU inference backend on NVIDIA CUDA (default: `OhRats/Qwen3.5-9B-Water` `4.0b`) and MLX on Apple Silicon. CPU-only systems are not supported.

- `legacy/pyside-v0.1.2` tag = pre-consolidation PySide6 Linux release (`b135c4e`).
- Silent Mode (`silent_blink_mode`) is experimental and opt-in until fully hardware-verified.

## Read in this order

1. **`.agents/skills/keyless-engine/SKILL.md`** — restart/probe the control plane.
2. **`.agents/skills/reliability/SKILL.md`** — the app always works; errors are designed out.
3. **`.agents/skills/ohrats-ui/SKILL.md`** and **`.agents/skills/permissions-flow/SKILL.md`** — before touching UI or permissions.

The source states behavior. Do not add status, file-map, or changelog-style
docs: they drift. `openspec/` holds change proposals and verifiable
requirement deltas. Start work with the `openspec-propose` skill.

## State docs

This file's "Current state" and "Next tasks" are the handoff; keep them true.
History lives in git.

## Non-negotiable rules

1. **No old model.** Do not import, copy, or paraphrase `legacy-gaze-v1` code, losses, gates, anchors, or calibration UX. The old stack was deleted for a reason.
2. **Target-level intent, not pixel calibration.** The product decision is a distribution over candidate targets. Pixel error is diagnostic only.
3. **Never move the real pointer implicitly.** The eye cursor is the cua-driver overlay. The hardware pointer moves only when the user moves it. `run_gaze_loop(..., move_enabled=False)` must stay the safe default when no overlay is available.
4. **Exactly one cursor.** The handoff in `platform/macos/pointer_mode.py` is synchronous: disable the eye overlay, then show the hardware pointer (and the reverse). Do not reintroduce a second overlay or an idle-hidden eye cursor.
5. **The mouse is a teacher.** Natural clicks and corrections are labels. `steer to mouse` is a UI mode switch, never a global calibration anchor.
6. **Data flywheel first.** No model work before `keyless.gaze.collect` + replay + metrics exist.
7. **The app must start voice-only.** If no gaze publisher exists, the daemon prints a notice and runs voice. Do not restore a calibration-file startup gate.
8. **Proofs, baselines, kill criteria.** Every model claim needs a baseline, a session-held-out metric, and a falsifier (the condition that kills the claim).
9. **No universal architecture claims.** "Provably best" is conditional; state the assumptions.
10. **UI changes are verified by sight, and aesthetics is a requirement.** Before reporting any UI change done, restart the daemon, load the page in a browser (Claude Browser pane at `http://127.0.0.1:8766`), trigger every state you touched (empty, error, with/without optional parts, dark and light), and look at a screenshot. Check for layout shift, `hidden` attributes overridden by `display`, shouty uppercase buttons, redundant controls, and empty boxes. Fix what looks bad before showing the user. Messages that ask the user to do something are structured UI (one row per item, status, and its own action button), never a text blob with unicode bullets. Read `.agents/skills/ohrats-ui/SKILL.md` (one primary action per surface, sentence case, no unicode separators, no decoration) and `.agents/skills/permissions-flow/SKILL.md` (one pane at a time; restart hint) before touching UI or permissions. Also consult the design guidance (`mcp__claude-artifacts__guide` topic `design`) when building new UI.
11. **The agent restarts, never the user.** `127.0.0.1:8766` must always serve the code being worked on. After any change to Python, web assets or config the running app reads, run `scripts/dev-restart.sh` from the checkout or worktree you edited (it kills the old server and every stray `keyless.main run` engine, then serves that checkout), then `POST /v1/start` if voice was running. Do it yourself before reporting; never tell the user to restart, reload or relaunch anything. Hard-reload the browser pane so cached assets are refreshed.
12. **Errors are designed out, not shown.** A user must never reach an action that can only fail. Controls exist only when their preconditions (permission, device, engine, model) hold; otherwise the control is replaced by its fix (a row with its own action button). Preflight instead of catch, typed outcome states instead of 5xx, one server-owned source of truth, idempotent actions, reconnecting streams. Read `.agents/skills/reliability/SKILL.md` before adding or changing any control, route, device access or permission flow.
13. **Web UI tooling is bun and TypeScript.** Never use node or npm. Check and build web code with bun.


## Current state (2026-12-05)

- Legacy model deleted, including the pursuit warm-up stack (`gaze/calibration.py`, `pursuit.py`, `stage.py`, `profile.py`). Calibration routes and UI are gone. Onboarding is one server-owned step table (`core/onboarding.py`, exposed by `GET /v1/setup` schema 2): welcome, one row per missing permission, done.
- New seam: `src/keyless/gaze/` (`GazeFrame`, `GazeSource`, `SharedMemoryGazeSource`, `run_gaze_loop`).
- Flywheel CLIs exist and work: `keyless gaze record|replay|eval-candidates|probe`. Schema v0 events, `SessionCollector`, replay + metrics, `CandidateGenerator` (AX/DOM/OCR/visual), nearest-pixel baseline.
- Probe harness: `gaze/experiment.py` + `gaze probe` CLI (frozen-embedding head vs `baseline_top1`, session-level split, explicit beats/falsified verdict). No backbone wired yet.
- Live-preview policy (user decision 2026-11-23): predictions displayed in real time from Phase 1 with whatever scorer exists, display-only; frozen-eval gate for online updates deferred to Phase 4; reversibility always required.
- OpenSpec initialized (`openspec/`): change proposals + verifiable requirement deltas.
- Daemon: attaches to the shared-memory gaze channel if present; otherwise voice-only. No in-process model. **No real gaze source publishes to that channel yet — that is the current gap.**
- Single cursor: `src/keyless/platform/macos/pointer_mode.py` is an explicit `CursorState` transition table (hardware, eye overlay, degraded) with rollback when an OS hide/show call fails; overlay in `src/keyless/platform/cua/agent_cursor/`.
- Layering is enforced by `tests/unit/test_architecture.py`: config < platform, input < gaze, voice, models, vision, targeting < routing, browser < ipc, web < daemon < cli. No cycles, no file over 800 lines, empty allowlists. Keep them empty.
- State machines with transition tables: cursor, daemon lifecycle and session phase, onboarding, voice listener, model download, updater. Lean models of cursor, lifecycle, listener and the shared-memory seqlock in `proofs/lean` (`lake build`).
- UI: strict TypeScript web UI (`src/keyless/web/ts/`, built with `bun` to `src/keyless/web/static/app.js`) served on `127.0.0.1:8766`, with a full-screen Cluely-style permission gate (`Quit and reopen`), 3-tab Settings (`General`, `AI`, `Commands`), expandable Activity breakdown, and a native macOS floating `NSPanel` HUD (`platform/macos/assistant_hud.py`).
- macOS Accessibility & System-1/System-2 AI (`openspec/changes/system1-macos-ax-and-d1/`): native `AXUIElement` bridge (`platform/macos/accessibility.py`, fast-path Tier-0.5 clicks in ~20 ms, 100% live labeled hit rate), fast in-memory `Quartz` screen capture (~22 ms warm), `LiquidAI/d1-2B-MLX-8bit` System-1 stdio worker (`models/d1_system1.py`, 0% FAR chatter gate @ ~88-130 ms, semantic AX disambiguation `select_ax`, calibrated native-crop `box` grounding), and native `MlxVlmProvider` (`models/providers/mlx_vlm.py`) for local `LFM3-VL-2B` screenshot-aware Q&A. Browser control is the WebExtension bridge only: it drives the user's own Chrome (no Playwright, no second browser).
- HUD capture policy: the native HUD (`Keyless HUD` window) is visible to the user's own screenshots but omitted from Keyless's captures (`platform/macos/screen.py` composites all other windows). Its thinking box streams live model reasoning (`models/reasoning.py` tap, `model` in `assistant.json`).
- Tests: a small suite (~203 tests, ~3.5s) that guards only invariants and contracts: architecture, cursor safety, state-machine tables, voice-only startup, wire formats, metrics, config round-trip, CLI command tree. Prefer making an illegal state unrepresentable over adding a test; do not add example tests that pin implementation details.

## Next tasks (in order)

1. **Live gaze source** — webcam → MediaPipe face/iris landmarks → gaze pixel (cold-start mapping from natural clicks, no dot grid) → publish to the shared-memory channel. This is the only missing input for live preview.
2. **Live preview loop + UI** — throttled screen capture → `CandidateGenerator` → nearest-candidate scorer → overlay highlight of top-1/top-3, display-only; every frame/click logged as a schema-v0 session.
3. **Real sessions, real gate** — record natural sessions on this machine; run `gaze eval-candidates` (Phase 1 gate >95% recall on real clicks) and `gaze replay`/`gaze probe` against `baseline_top1`.
4. **Candidate generator recall gate** — must clear >95% on real sessions, not just synthetic.
5. **Offline target scorer** — two-tower model; EG2 wrapper implementing the `EmbeddingExtractor` protocol; baseline against nearest-candidate-to-pixel.
6. **Temporal + uncertainty** — only after the offline scorer beats the baseline.
7. **Online adaptation / DAgger** — from Phase 4, with the frozen held-out gate; reversible updates.

## Commands

```bash
# Python tests
.venv/bin/python -m pytest tests -q

# Compile check
.venv/bin/python -m compileall -q src

# Web UI (bun, never node or npm); the build output is committed to static/app.js
scripts/build-web.sh               # typecheck src/keyless/web/ts, then build static/app.js
scripts/build-extension.sh         # typecheck extension/src, then build extension/{background,content_script}.js
bunx tsc --noEmit -p src/keyless/web/tsconfig.json
bun build src/keyless/web/ts/app.ts --outdir src/keyless/web/static --target browser --format esm

# Control plane
scripts/dev-restart.sh            # serve this checkout on :8766, kill stray engines
curl -s http://127.0.0.1:8766/v1/status
curl -s -X POST http://127.0.0.1:8766/v1/start

# Logs
tail -f ~/Library/Logs/Keyless/daemon.log
```

## Where things live

| Area | Path |
|---|---|
| Gaze seam | `src/keyless/gaze/` |
| CLI | `src/keyless/cli/` |
| Daemon composition | `src/keyless/daemon/` |
| cua eye overlay | `src/keyless/platform/cua/agent_cursor/` |
| Single-cursor arbitration | `src/keyless/platform/macos/pointer_mode.py` |
| Shared-memory channel | `src/keyless/gaze/channel.py`, `src/keyless/gaze/shared_memory.py` |
| Control plane | `src/keyless/ipc/control.py`, routes in `src/keyless/ipc/routes.py` |
| Voice routing | `src/keyless/routing/` (parsing and dispatch only) |
| Voice input | `src/keyless/voice/` |
| Spoken-target resolution | `src/keyless/targeting/` (tier ladder: DOM, accessibility, screen, VLM) |
| UI detector / candidates | `src/keyless/vision/ui_detector.py` |
| macOS AX & Native HUD | `src/keyless/platform/macos/accessibility.py`, `src/keyless/platform/macos/assistant_hud.py` |
| System-1 (`d1-2B`) & MLX-VLM | `src/keyless/models/d1_system1.py`, `src/keyless/models/providers/mlx_vlm.py` |
| Web UI (TypeScript + bun) | `src/keyless/web/ts/`, built bundle `src/keyless/web/static/app.js` |

## Handoff checklist

Before ending a session:

- [ ] Working tree clean; commits on `alt`, not `main`.
- [ ] Tests run and green (`pytest tests -q`).
- [ ] New model work has a baseline, metric, and kill criterion.
- [ ] This file's "Current state" and "Next tasks" still match reality.
- [ ] No old-model imports or calibration gates reintroduced.
