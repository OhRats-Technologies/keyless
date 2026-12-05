# Spec Delta

## Purpose

Tests exist to protect contracts, invariants and boundaries, not to freeze private
structure. This spec makes the refactor testable without hardware, threads or sleeps, and
makes the new architecture claims (layering, size, state machines) fail loudly when they
regress.

## ADDED Requirements

### Requirement: Contracts and invariants over implementation details
Tests SHALL assert observable behavior, wire formats, public types and invariants. Tests
that pin private method names, call order, internal field layout or duplicated behavior
SHALL be deleted or rewritten. A test that cannot fail when the implementation is
legitimately refactored SHALL be removed.

#### Scenario: Refactor does not break the suite
- **WHEN** a module is split into smaller modules with the same public behavior
- **THEN** its contract tests pass unchanged and only tests that pinned the old internal
  structure are removed

#### Scenario: Boundary tests are kept
- **WHEN** a CLI command, HTTP route, config key, shared-memory layout or extension
  message changes shape
- **THEN** a contract test fails and names the boundary

### Requirement: Exhaustive state-machine tests
Every explicit state machine SHALL have a table-driven test that enumerates the full
finite `(state, event)` space, asserts the resulting state or the explicit rejection, and
fails if a pair is missing. Randomized sequences SHALL be run through a deterministic
simulation as an additional guard.

#### Scenario: Missing transition is caught
- **WHEN** a new state or event is added without a transition-table row
- **THEN** the exhaustive test fails before the code can ship

#### Scenario: Random sequences preserve invariants
- **WHEN** hypothesis drives a random event sequence through the cursor, lifecycle,
  listener or updater simulation
- **THEN** the invariant assertions hold after every step and any counterexample is
  minimized and reported

### Requirement: Deterministic simulation seams
Code that depends on time, randomness, threads, hardware or process I/O SHALL accept an
injected clock, seeded RNG, frame source or I/O seam. Tests SHALL use fakes and SHALL NOT
sleep, race threads, open a real camera, take over the real pointer, or depend on the
network.

#### Scenario: No sleeps or real hardware
- **WHEN** the fast test suite runs
- **THEN** state-machine and lifecycle tests complete with fake time and fake I/O and do
  not touch the pointer, camera, overlay or network

#### Scenario: Fake clock is shared
- **WHEN** a test needs time
- **THEN** it uses the shared deterministic `FakeClock` and seeded RNG fixtures rather
  than `time.sleep`, wall-clock reads or an unseeded random source

### Requirement: Property tests for round trips and invariants
Wire formats and transforms SHALL have hypothesis round-trip properties:
schema-v0 session events, the shared-memory frame encoding, IPC and browser-bridge
messages, config load/dump plus migration idempotence, and gaze coordinate transforms.
Metric properties SHALL include bounds and monotonicity (for example recall in `[0, 1]`,
recall monotone in `k`, and a baseline that agrees with its definition).

#### Scenario: Encode then decode is identity
- **WHEN** an arbitrary valid message or event is encoded and decoded
- **THEN** the decoded value equals the original and unknown versions/tags are rejected

#### Scenario: Session split does not leak
- **WHEN** sessions are divided into train and held-out splits
- **THEN** no session id appears on both sides, for every generated input

### Requirement: Architecture is tested, not just documented
A test SHALL parse every module under `src/keyless/` with `ast`, assert the dependency
direction and the absence of package cycles, and assert the module-size ceiling. Known
pre-existing violations SHALL be listed in one explicit allowlist with a reason; the
allowlist SHALL be empty of new debt and SHALL shrink as the packages are fixed.

#### Scenario: Layering regression fails CI
- **WHEN** any new lower-to-higher import or new package cycle is introduced
- **THEN** `tests/unit/test_architecture.py` fails with the offending edge

#### Scenario: Allowlist is visible debt
- **WHEN** the allowlist is read
- **THEN** every entry names a file or edge and a reason, and no entry is stale

### Requirement: Boundary preservation is verified end to end
The change SHALL capture the `keyless --help` output and each subcommand's `--help`
before and after the CLI restructure and diff them; it SHALL exercise the live HTTP routes
and the record/replay/eval-candidates/probe flywheel commands against the new layout. Unit
tests alone SHALL NOT be accepted as verification of a boundary-preserving refactor.

#### Scenario: CLI surface is unchanged
- **WHEN** the before/after `--help` captures are diffed
- **THEN** every command, flag and exit code is identical except for explicitly deleted,
  provably dead or legacy calibration commands

#### Scenario: Engine still serves the UI
- **WHEN** the daemon is restarted and the web UI loads on `127.0.0.1:8766`
- **THEN** the routes the static UI calls respond with the same JSON shapes and the page
  reaches its normal state
