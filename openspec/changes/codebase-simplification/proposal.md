# Proposal

## Why

The codebase grew by accretion. Two packages claim the routing name (`keyless/router/`
and `keyless/routing/`), two claim voice I/O (`keyless/audio/` and `keyless/voice/`), and
the two browser extensions carry a copy of the same logic. Single modules absorb whole
subsystems: `main.py` is 1,520 lines, `router/dispatcher.py` 1,261, `web/runtime.py` 1,188,
`ipc/control.py` 1,098, `browser/session.py` 1,017, `gaze/monocular.py` 1,012, and
`daemon.py`, `core/ui_contract.py`, `platform/cua/agent_cursor.py`,
`platform/linux/accessibility.py`, `audio/active_listener.py` and `ipc/firefox_bridge.py`
are all over 600. The graph also runs uphill: `config` imports `platform`, `platform`
imports `gaze`/`ipc`/`models`, and `ipc` imports `web`, diagnostics and models. Dead and
legacy code is still selected at import time: the legacy gaze calibration/pursuit stack
(`gaze/calibration.py`, `pursuit.py`, `stage.py`, `learner.py`, `profile.py`), the Windows
platform stub, `vision/one_euro.py`, unreachable platform modules and stray root scripts.
The result is hard for a newcomer or an agent to hold in their head, and every new
capability pays the coupling tax.

This change serves AGENTS.md "Next tasks" 1–3: a live gaze source, a live preview loop and
real flywheel sessions cannot be built and maintained on duplicated packages, uphill
imports, implicit modes encoded in booleans, and tests that pin implementation details.
It also enforces non-negotiable rules 1, 3, 4 and 7 structurally rather than by review:
no legacy calibration stack, the pointer never moves implicitly, exactly one cursor, and
voice-only startup.

## What Changes

- Consolidate one package per responsibility: merge `router/` + `routing/` into
  `keyless/routing/`; merge `audio/` + `voice/` into `keyless/voice/`; consolidate the
  Chrome and Firefox extensions behind one shared source where the manifests allow.
- Delete legacy and dead code: the calibration/pursuit/stage/learner/profile gaze stack,
  the Windows platform stub, `vision/one_euro.py`, statically unreachable platform
  modules, `audio/quick_test.py`, the root `main.py` shim, the empty `build/` and
  `src/keyless/ui/` trees, stale tests and stale scripts. Delete more than half of the
  Python in the repo.
- Replace `src/keyless/main.py` with a `keyless/cli/` package: one small module per
  command group; each command is a thin adapter over a library function. Preserve every
  command, flag and exit code; prove it by diffing `--help` before and after.
- Split every module over about 500 lines by responsibility (not by line count) and never
  into `utils`, `helpers` or `misc`. Aim for 300–500 lines; a hard ceiling of 800 is
  enforced by an architecture test.
- Enforce the dependency direction
  `config < platform,input < gaze,voice,models,vision < routing,browser < ipc,web < daemon < cli`.
  Break the existing uphill edges (`config -> platform`, `platform -> gaze/ipc/models`,
  `ipc -> web/diagnostics/models`) with dependency injection from the daemon composition
  root. No import cycles between top-level packages.
- Make the four mode-carrying subsystems explicit state machines with transition tables:
  cursor ownership handoff, app lifecycle (including onboarding), active listening, and
  the updater. Illegal transitions raise; every `(state, event)` pair is tested.
- Add deterministic-simulation seams: an injected clock, seeded RNG, frame source, and
  fake overlay/pointer/frame I/O, so state-machine and lifecycle tests run with no
  sleeps, threads or real hardware.
- Adopt a test policy of contracts and invariants over implementation details: property
  tests for round trips (schema-v0 events, shared-memory frames, IPC messages, coordinate
  transforms, config load/dump), exhaustive transition-table tests, and API/CLI boundary
  tests. Delete tests that pin private structure or duplicate another test.
- Preserve every external boundary: `keyless` CLI commands/flags/exit codes, HTTP routes
  and JSON shapes on `127.0.0.1:8766`, config keys and file formats, the shared-memory and
  IPC wire formats, and the browser-extension protocol. Only provably dead boundary
  surface is removed, and it is named in the change report.

## Capabilities

### New Capabilities

- `architecture`: one package per responsibility, bounded module size, acyclic layering,
  explicit state machines, and unrepresentable illegal states.
- `testing`: deterministic simulation seams, exhaustive transition tables, property-based
  round trips, and contract/invariant tests instead of implementation-detail tests.

### Modified Capabilities

(none — no main specs exist yet; this change establishes both. The legacy proposals
`pursuit-onboarding` and `unify-ui-contract-renderers` were already removed with the
code they described.)

## Out of Scope

- No new product features and no changes to user-visible behavior, copy, styling or
  information architecture. The web UI is not redesigned; dead JS/CSS/HTML and dead
  routes are deleted, and anything visual is left for a sighted visual check.
- No model work, no scorer, no calibration of any kind (AGENTS.md rule 1). Pixel error
  stays diagnostic; target-level intent is untouched.
- No new dependencies. `hypothesis` is the only property-testing library used.
- No changes to `AGENTS.md`, `proofs/`, `chrome_ext/`/`firefox_ext/` manifests beyond
  what the browser slice needs, or to the deployed marketing `site/`.
- No merge to `main`; this lands on `alt` after the refactor swarm is merged.

## Impact

- Affected packages: every package under `src/keyless/`, `tests/`, `scripts/`, repo root,
  `packaging/`, `.github/workflows/`, `openspec/` and `.agents/skills/`.
- Entry point in `pyproject.toml` changes from `keyless.main:app` to the `keyless/cli/`
  package. All commands and flags are preserved.
- Security/safety: the cursor handoff and the shared-memory frame protocol are the two
  safety-critical surfaces; their invariants gain exhaustive and property tests, and the
  `proofs/` slice receives Lean models of both.
- Tests: baseline is 414 passed, 2 skipped. New architecture, cycle, transition-table,
  property and boundary tests replace example tests that pinned internals.
