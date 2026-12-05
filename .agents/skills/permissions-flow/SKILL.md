---
name: permissions-flow
description: >-
  Verify, troubleshoot, and reset macOS TCC permissions for Keyless
  (Accessibility, Screen Recording, Camera, Microphone). Use when onboarding
  or permission grants look stuck, toggles don't register, "already enabled it
  but Keyless doesn't see it", switching panes steals focus, restarting after a
  grant, or resetting/revoking permissions: "check permissions", "permission
  flow", "tccutil reset", "restart to apply grant".
---

# macOS permissions / TCC flow

Required: camera, microphone, Accessibility. Optional: Screen Recording.
Input Monitoring is only needed for listen-only event taps (passive click
capture), so request it when that feature is on. Open one Settings pane at a time (parallel panes steal focus from each
other). TCC caches grants per process, so a grant flipped in System Settings
needs an app restart to apply.

Grants are tied to the app's code identity. An ad-hoc signature changes on
every rebuild and silently wipes grants; stale duplicate entries can be cleared
with `tccutil reset <service> party.ohrats.Keyless`.

## Web setup card

`GET /v1/permissions/setup` returns
`{host, steps:[{id, state, needs_restart}]}`; the web UI shows a checklist
(`renderSetupCard` in `src/keyless/web/static/`) with one row per missing
grant. Rules:

- The setup card leaves Input Monitoring out; the feature that needs it
  (passive click capture) requests it explicitly.
- One accent button per card: the first missing row, or "Restart Keyless to
  apply" when any row has `needs_restart`. Others are ghost buttons.
- Never tell the user to restart in prose. `needs_restart` is computed by
  probing grants in a fresh subprocess (`_fresh_states`): granted there but not
  in the long-running daemon means a relaunch is required (Hex's
  `ScreenAccess::NeedsRestart`). The button calls `POST /v1/app/restart`, which
  re-execs the daemon; the page waits, restarts voice, and reloads.
- The card polls every 3 s, so a grant flipped in System Settings appears
  without user action, and the card hides when all are granted.
- The drag tile (`platform/macos/drag_guide.py`) always represents
  `Keyless.app`, never the Python interpreter.
- Verify by screenshot in every state (AGENTS.md rule 10). To fake a state,
  override `window.fetch` for `/v1/permissions/setup` in the browser pane.

## Verify

1. `keyless doctor` or `GET /v1/doctor` reports TCC state.
2. `curl -s http://127.0.0.1:8766/v1/setup` shows onboarding state.
3. Flip a grant in System Settings and confirm the row updates or the restart
   button appears.

Do not try to bypass TCC; there is no supported programmatic grant. A grant for
the host (Terminal) is separate from the app's.
