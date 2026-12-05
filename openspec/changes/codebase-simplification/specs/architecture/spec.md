# Spec Delta

## Purpose

The repo structure itself is a product surface for every future contributor and agent.
One package owns each responsibility, modules stay small enough to hold in the head, the
import graph has one direction, and every mode-carrying subsystem is an explicit state
machine whose illegal states cannot be constructed. These requirements make the
AGENTS.md non-negotiables (no legacy model, one cursor, pointer moves only on user input,
voice-only startup) structural facts rather than review conventions.

## ADDED Requirements

### Requirement: One package per responsibility
Each capability SHALL live in exactly one top-level package under `src/keyless/`; there
SHALL NOT be two packages whose names or purposes overlap (`router`/`routing`,
`audio`/`voice`). The Chrome and Firefox extensions SHALL share one source of truth for
their common logic where their manifests allow it.

#### Scenario: Duplicate packages are gone
- **WHEN** the package tree under `src/keyless/` is listed after the change
- **THEN** `keyless/routing/` exists and `keyless/router/` does not, and `keyless/voice/`
  exists and `keyless/audio/` does not

#### Scenario: Extension logic is single-sourced
- **WHEN** a shared extension behavior is changed
- **THEN** the change is made once in the shared source and both built extensions reflect
  it without editing two copies by hand

### Requirement: Bounded module size
A source module SHOULD be between 300 and 500 lines. A module over 500 lines SHALL carry
a reason in its change report. No module SHALL exceed 800 lines; this ceiling is enforced
by a test so it can never regress silently.

#### Scenario: Oversized module fails the gate
- **WHEN** a module under `src/keyless/` grows past 800 lines
- **THEN** `tests/unit/test_architecture.py` fails and names the file

#### Scenario: Split by responsibility
- **WHEN** a large module is split
- **THEN** each resulting module owns one responsibility and none is named `utils`,
  `helpers` or `misc`

### Requirement: Acyclic layered dependencies
Imports between top-level packages SHALL follow exactly one direction:
`config < platform,input < gaze,voice,models,vision < routing,browser < ipc,web < daemon < cli`.
A lower layer SHALL NOT import a higher one, and there SHALL be no import cycle between
top-level packages. Pre-existing violations SHALL be listed in one explicit, shrinking
allowlist; new violations SHALL fail the architecture test.

#### Scenario: Uphill import is rejected
- **WHEN** a module in `config`, `platform` or `input` imports `daemon`, `web`, `ipc`,
  `routing`, `browser` or `cli`
- **THEN** the architecture test fails unless that exact edge is in the allowlist

#### Scenario: Cycle is rejected
- **WHEN** two top-level packages import each other directly or transitively
- **THEN** the cycle test fails and prints the cycle path

#### Scenario: Composition root injects upward capabilities
- **WHEN** a lower-layer component needs behavior owned by a higher layer (for example a
  platform module needs a gaze or model callback)
- **THEN** the daemon composes it by dependency injection and the lower module depends on
  a protocol, not on an upward import

### Requirement: Explicit state machines with transition tables
Cursor ownership, app lifecycle (including onboarding), active listening, and the updater
SHALL each be modeled as one explicit state type plus a transition function or table.
Every legal `(state, event)` pair SHALL be enumerated, and every illegal pair SHALL raise
rather than being silently ignored. Mode SHALL NOT be encoded by a collection of booleans
or optional fields that can disagree.

#### Scenario: Illegal transition raises
- **WHEN** a transition table is given a `(state, event)` pair it does not define
- **THEN** the transition function raises a typed error and no state changes

#### Scenario: Every pair is covered
- **WHEN** a state machine's test suite runs
- **THEN** it asserts an outcome (new state or explicit rejection) for every
  `(state, event)` pair in the machine's finite state space

#### Scenario: Cursor handoff has no intermediate mode
- **WHEN** the user takes over from the eye overlay or hands back to it
- **THEN** the handoff goes through the defined transitional/degraded states only, never
  through a state where two cursors are visible

### Requirement: Illegal states are unrepresentable
Units, modes, ownership and protocols SHALL be modeled with `NewType` or unit-tagged
values, enums or `Literal` states, frozen dataclasses, tagged unions and validating smart
constructors. `Optional` soup, boolean flags that encode a mode, and parallel fields that
can disagree SHALL NOT be used for these concepts.

#### Scenario: Coordinate units cannot be mixed
- **WHEN** a pixel coordinate is passed where a normalized or screen-point coordinate is
  required
- **THEN** the code fails at the type boundary or the smart constructor, not at runtime
  after a wrong cursor move

#### Scenario: Wire protocol is a tagged union
- **WHEN** the shared-memory frame or IPC/bridge message is encoded and decoded
- **THEN** the decoder accepts exactly the declared tags and versions and rejects unknown
  tags without producing a partially valid message

### Requirement: Safety invariants survive the refactor
After the change, the cursor subsystem SHALL still guarantee "exactly one cursor visible"
and "the hardware pointer never moves unless the user moves it". `run_gaze_loop` SHALL
keep `move_enabled=False` as its safe default. The daemon SHALL still start voice-only
when no gaze publisher exists. No calibration file, grid or gate SHALL be required at
startup, and no legacy gaze-v1 code, losses, anchors or calibration UX SHALL remain.

#### Scenario: No publisher, voice still starts
- **WHEN** the daemon starts with no gaze publisher on the shared-memory channel
- **THEN** it logs the voice-only notice and reaches the running state

#### Scenario: No implicit pointer motion
- **WHEN** the eye overlay is unavailable and the gaze loop runs with `move_enabled=False`
- **THEN** the hardware pointer position is unchanged

#### Scenario: Legacy calibration is absent
- **WHEN** `src/keyless/` is searched for the legacy calibration, pursuit, dot-grid or
  anchor vocabulary
- **THEN** no production module implements or gates on it
