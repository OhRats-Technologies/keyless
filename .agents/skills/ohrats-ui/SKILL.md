---
name: ohrats-ui
description: >-
  The OhRats UI standard for the Keyless web UI (`src/keyless/web/static/`). Use before writing, reviewing, or finishing any UI work: screens,
  onboarding, settings, home/activity surfaces, copy, spacing, or copy.
  Triggers: "restyle home", "redesign onboarding", "add a settings card",
  "fix the UI", "remove marketing copy", "capability-gated", "visual finish
  gate", "does this screen look right".
---

# OhRats UI standard

Keyless is a precision instrument, not a landing page. The only UI is the web
app in `src/keyless/web/static/`, served by the daemon. Use CSS variables from
`styles.css`; never hardcode a color, radius, or spacing value.

## Rules

1. **Calm and restrained.** High contrast, hairline borders, generous
   whitespace, no gradients or decoration. No marketing copy, filler
   paragraphs, or exclamation marks.
2. **One primary action per surface.** Exactly one accent-filled button.
   Secondary actions are ghost or link buttons.
3. **Capability-gated.** Render a feature only when the engine reports it
   (`/v1/doctor`). Omit unsupported features; never ship a disabled imitation.
4. **Progressive disclosure.** Everyday controls on the surface; diagnostics
   and advanced settings behind a disclosure.
5. **Typography.** Sentence case everywhere. Monospace only for telemetry
   numbers and identifiers.
6. **Requests to the user are structured UI**: one row per item with status and
   its own action button, never a text blob.

## Copy & Anti-Slop Standard

- Say what is true and what the user can do now. If a capability is not shipped,
  omit it; if the user asks, the honest line is "not installed yet".
- Gaze v2 learns from natural clicks and voice corrections. There is no
  calibration grid, no "steer to mouse", and no "recenter gaze" step. Do not
  reintroduce that vocabulary.
- **Never use Unicode middle-dot (`·`) separators, decorative emoji/bullets, or filler prose.**
  Use layout spacing, real borders, colons, slashes, or parentheses instead of `·` chains.
- **Never truncate errors into a bottom bar.** Render actionable errors inline next to the
  control that failed, with a full readable message and a Copy button so the user can inspect
  or copy the exact command/error.

## Visual finish gate (mandatory)

Before closing any UI task, restart the daemon, open `http://127.0.0.1:8766`,
trigger every state you touched (empty, error, optional parts, dark and light)
and look at a screenshot. Passing tests is not visual verification.

- No calibration, no pixel anchors (see AGENTS.md).
