# Tasks

## 1. Foundations
- [ ] 1.1 Add `tests/unit/test_architecture.py`: parse every module under `src/keyless/` with `ast`, assert `config < platform,input < gaze,voice,models,vision < routing,browser < ipc,web < daemon < cli`, assert no top-level package cycles, and assert the 800-line hard ceiling. Record current debt in one explicit allowlist with a reason per entry.
- [ ] 1.2 Add shared deterministic `FakeClock`, seeded-RNG and fake-I/O fixtures to `tests/conftest.py`; adopt them in state-machine tests.
- [ ] 1.3 Capture `keyless --help` and every subcommand `--help` as the pre-refactor baseline.

## 2. Delete legacy and dead code
- [ ] 2.1 Delete the legacy gaze stack left after the model removal: `gaze/calibration.py`, `pursuit.py`, `stage.py`, `learner.py`, `profile.py`, the legacy `/v1/calibration*` and `/v1/calibrate` surface, and their tests. Keep `GazeFrame`, `GazeSource`, `SharedMemoryGazeSource`, `run_gaze_loop`.
- [ ] 2.2 Delete the Windows platform stub package if every module is an unreachable 8-line stub; make the platform factory honest about supported operating systems.
- [ ] 2.3 Verify by grep (including `importlib`, `__import__` and `"keyless.` strings) then delete statically unreachable platform modules, `vision/one_euro.py`, `audio/quick_test.py`, the root `main.py` shim, empty `build/` and `src/keyless/ui/` trees, stale scripts and stale tests.
- [ ] 2.4 Remove dead routes, dead static JS/CSS/HTML, dead provider code and speculative dispatch paths only where nothing in `src`, `tests`, `web/static`, `scripts`, `packaging`, `site` or the extensions references them; list each removal in the change report.

## 3. Consolidate packages
- [ ] 3.1 Merge `keyless/router/` and `keyless/routing/` into `keyless/routing/`; delete the duplicate package and update importers.
- [ ] 3.2 Merge `keyless/audio/` and `keyless/voice/` into `keyless/voice/`; delete the duplicate STT/audio-IO path.
- [ ] 3.3 Consolidate `chrome_ext/` and `firefox_ext/` behind one shared source copied into both where the manifests allow.
- [ ] 3.4 Replace `src/keyless/main.py` with a `keyless/cli/` package: one module per command group, each command a thin adapter over a library function; update the `pyproject.toml` entry point.

## 4. Split monoliths by responsibility
- [ ] 4.1 Split `routing/dispatcher.py` and `gaze_vlm_clicker.py`; make command parsing a pure function over a typed `Command` union with a small executor interface.
- [ ] 4.2 Split `web/runtime.py`; audit `web/static` for dead assets.
- [ ] 4.3 Split `ipc/control.py` into a route table plus per-resource handlers; split `browser/session.py`, `browser` bridge, `gaze/monocular.py`, `gaze/displays.py`, the flywheel `recorder.py` and `curate.py`, `active_listener.py`, `providers/acp.py`, `core/ui_contract.py`, `updater.py`, `platform/cua/agent_cursor.py` and `platform/linux/accessibility.py`.
- [ ] 4.4 Nothing named `utils`, `helpers` or `misc`; every module over 500 lines carries a one-line reason in the report.

## 5. Explicit state machines
- [ ] 5.1 Cursor ownership handoff (`platform/macos/pointer_mode.py`, `platform/cua/`): states for hardware-visible, eye-overlay, and the transitional/degraded states; transition table; "exactly one cursor visible" and "pointer moves only on user input" unrepresentable-illegal; exhaustive `(state, event)` test and a hypothesis deterministic simulation with a fake clock, fake overlay and fake pointer.
- [ ] 5.2 App lifecycle and onboarding (`core/lifecycle.py`, daemon composition): explicit states and transition table; prove voice-only startup without a gaze publisher with fakes.
- [ ] 5.3 Active listening (`voice/active_listener.py`): idle/armed/capturing/transcribing states; injected clock and frame source; exhaustive and simulation tests.
- [ ] 5.4 Updater and model download: absent/downloading/verifying/verified/corrupt/applying/failed states; transition table, exhaustive test, and a secrets-never-logged test.

## 6. Typed boundaries and wire formats
- [ ] 6.1 Make schema-v0 gaze events a tagged union with a hypothesis serialize/parse round trip and version invariants.
- [ ] 6.2 Formalize the shared-memory frame layout (offsets, sizes, version) as one frozen spec with a hypothesis encode/decode round trip; model the writer/reader seqlock and add a torn-frame test.
- [ ] 6.3 Make the browser bridge protocol a typed tagged union with a round-trip property test.
- [ ] 6.4 Add `NewType`/unit types for pixel, point and normalized coordinates and display geometry; add hypothesis bounds/round-trip properties for coordinate transforms.
- [ ] 6.5 Give config specs and schema smart constructors with validation; add hypothesis load/dump round trip and migration idempotence; remove the `config -> platform` import.

## 7. Break uphill imports with dependency injection
- [ ] 7.1 Remove `platform -> gaze/ipc/models` upward imports; inject the needed capabilities from the daemon.
- [ ] 7.2 Remove `ipc -> web/diagnostics/models` upward imports where possible; inject from the daemon.
- [ ] 7.3 Make `daemon.py` pure wiring: construct components, inject dependencies, start and stop.
- [ ] 7.4 Shrink the architecture allowlist to only the debt that genuinely cannot be fixed in this change.

## 8. Tests policy
- [ ] 8.1 Delete tests that pin implementation details, duplicate another test, or cover deleted code; keep and strengthen contract and invariant tests.
- [ ] 8.2 Add table tests for `command_splitter`/command parsing, and properties for metrics (bounds, monotone in `k`, baseline consistency) and for the session-level split (no session id leaks).
- [ ] 8.3 Replace example tests for state machines with exhaustive transition-table tests; keep one seeded hypothesis simulation per machine.
- [ ] 8.4 Ensure the fast suite has no sleeps, no real camera, no real pointer, no overlay and no network.

## 9. Skills and OpenSpec
- [ ] 9.1 Update `.agents/skills/` paths and commands that this change moves or deletes (CLI entry point, control-plane modules, overlay modules, removed calibration routes); the lead reconciles the final paths after merging.
- [ ] 9.2 Remove proposals/specs that describe deleted or legacy behavior; keep only this change plus the main specs it adds.

## 10. Verification (end-to-end, not only unit tests)
- [ ] 10.1 Diff the post-refactor `keyless --help` and every subcommand `--help` against the baseline in 1.3; every preserved command, flag and exit code matches, and each deleted command is named with proof it was dead or legacy calibration.
- [ ] 10.2 Start `keyless serve` on `127.0.0.1:8766` with no gaze publisher; confirm voice-only startup, `/v1/status`, `/v1/config`, `/v1/doctor`, `/v1/setup` and the routes the static UI calls, and load the page in a browser.
- [ ] 10.3 Run a short `keyless gaze record` -> `replay` -> `eval-candidates` -> `probe` session against the new layout.
- [ ] 10.4 Run `python -m compileall -q src`, `python -c "import keyless.daemon, keyless.cli"` (or the shared entry point) and the full test command; repo-wide Python is less than half its pre-refactor size.
