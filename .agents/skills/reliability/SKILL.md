---
name: reliability
description: >-
  The Keyless reliability standard: errors are designed out, not caught and shown.
  Use before adding or changing any control, route, device access, permission
  flow, background process or UI state. Triggers: "add a button", "new route",
  "start/stop", "camera", "microphone", "permission", "error toast",
  "showError", "500", "it just shows an error".
---

# Reliability: the app always works as intended

A user must never be able to reach an action that can only fail. An error message is
evidence of a design bug, not a feature. Fix the design so the failure state cannot be
represented.

## Rules

1. **Preconditions decide what exists.** Each control declares what it needs: a
   permission, a device, a running engine or a model. The UI renders it only when all of
   those hold. Otherwise the control *is the fix*: a structured row with the missing
   thing and its own action button (Allow, Open Settings, Download).
   - Never render a disabled control without the fix next to it.
   - Never render a navigation entry whose page can only show an error.
2. **Preflight, don't catch.** Before touching a device or the OS, check the
   precondition and branch on it:
   - TCC status before opening the camera;
   - the device list before choosing an index;
   - engine state before sending it work.

   An exception is only for what nobody could know in advance (unplugged mid-use, the
   OS revoked access). Even then, map it to a typed state, never to a string.
3. **Typed outcomes, not 500s.** An expected condition is a value: an enum or a tagged
   union such as `needs_permission`, `device_busy`, `no_device`, `starting`. Routes
   return 200 with that state. A 5xx means a programming bug, and a test or proof
   should make it impossible.
4. **One source of truth per state.** The server owns the state; the UI renders it. The
   UI never infers state from an error string and never keeps a second copy that can
   drift.
5. **Actions are idempotent and resumable.** Start while starting is a no-op. Stop
   while stopped is a no-op. Streams reconnect with backoff. A restarted daemon picks
   up where it left off. Background processes die with their parent.
6. **Words are the last resort.** If a failure truly cannot be designed out, show it
   inline next to the control that failed. Name the cause in plain words, and offer
   the one-step fix as a button. Never write "something went wrong" or "try again".
   Never stack a toast over the screen that caused it.
7. **Prove it on the real app.** Before reporting done:
   1. Run `scripts/dev-restart.sh`.
   2. Drive the real UI through every precondition you touched, including the
      failure paths: permission missing, permission denied, device absent,
      engine restarting, stream dropped.
   3. Confirm that no path ends in an error the user could not have avoided.

   Tests only cover what types cannot express.

## Checklist for any new control or route

- [ ] What does it need? It renders only when that holds, and is otherwise replaced by
      the fix.
- [ ] Every expected outcome is a typed state, so no 5xx is reachable from normal use.
- [ ] Repeated or concurrent calls are safe.
- [ ] I clicked it on a restarted daemon in each precondition state and saw no dead end.
