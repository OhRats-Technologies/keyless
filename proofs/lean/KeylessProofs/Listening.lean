/-!
# Listening state

Mirrors `audio/active_listener.py`.

The listener carries three implicit flags that together encode a mode: the
capture `phase` (`idle`, `capturing`, `stopped`), `sleeping` (voice-only sleep
after "go to sleep") and `muted` (suppressed while local TTS speaks). Only one
transition emits a command: the trailing-silence edge out of `capturing`, and
only when the listener is neither asleep nor muted. Muting aborts a capture, and
`stopped` is absorbing.

These lemmas pin the audible invariants: a sleeping or muted listener never
emits a command, a muted listener is never capturing, and once stopped the
phase never leaves `stopped`.
-/

namespace Keyless.Listening

inductive Phase
  | idle
  | capturing
  | stopped
deriving Repr, DecidableEq

structure State where
  phase : Phase
  sleeping : Bool
  muted : Bool
deriving Repr, DecidableEq

inductive Event
  | speech
  | silence
  | mute
  | unmute
  | sleepWord
  | wakeWord
  | stop
deriving Repr, DecidableEq

/-- One frame-level transition. The `Bool` is "this transition emits a command".
A stopped listener ignores every frame event, so `stopped` is absorbing even
through mute/unmute and trailing silence. -/
def step (s : State) : Event → State × Bool
  | .stop => (⟨.stopped, s.sleeping, s.muted⟩, false)
  | e =>
      if s.phase = .stopped then (s, false)
      else
        match e with
        | .stop => (s, false)
        | .mute => (⟨.idle, s.sleeping, true⟩, false)
        | .unmute => (⟨s.phase, s.sleeping, false⟩, false)
        | .speech =>
            if s.muted then (s, false)
            else (⟨.capturing, s.sleeping, s.muted⟩, false)
        | .silence =>
            if s.muted then (⟨.idle, s.sleeping, s.muted⟩, false)
            else
              match s.phase with
              | .capturing => (⟨.idle, s.sleeping, s.muted⟩, !s.sleeping)
              | _ => (s, false)
        | .sleepWord =>
            if s.muted then (s, false)
            else (⟨s.phase, true, s.muted⟩, false)
        | .wakeWord => (⟨s.phase, false, s.muted⟩, false)

/-- **No command while asleep.** A command is only emitted from a wake state. -/
theorem emitted_not_sleeping (s : State) (e : Event) (h : (step s e).2 = true) :
    s.sleeping = false := by
  revert h
  cases s with
  | mk phase sleeping muted =>
    cases phase <;> cases sleeping <;> cases muted <;> cases e <;> decide

/-- **No command while muted.** -/
theorem emitted_not_muted (s : State) (e : Event) (h : (step s e).2 = true) :
    s.muted = false := by
  revert h
  cases s with
  | mk phase sleeping muted =>
    cases phase <;> cases sleeping <;> cases muted <;> cases e <;> decide

/-- **Muting aborts capture and keeps it aborted.** -/
theorem muted_not_capturing (s : State) (h : s.muted = true → s.phase ≠ .capturing)
    (e : Event) : (step s e).1.muted = true → (step s e).1.phase ≠ .capturing := by
  revert h
  cases s with
  | mk phase sleeping muted =>
    cases phase <;> cases sleeping <;> cases muted <;> cases e <;> decide

/-- **Stopped is absorbing**: no frame event revives the listener. -/
theorem stopped_absorbing (s : State) (h : s.phase = .stopped) (e : Event) :
    (step s e).1.phase = .stopped := by
  revert h
  cases s with
  | mk phase sleeping muted =>
    cases phase <;> cases sleeping <;> cases muted <;> cases e <;> decide

/-- The folded state after a list of frame events. -/
def run (s : State) (es : List Event) : State :=
  es.foldl (fun s e => (step s e).1) s

/-- **A muted listener is never capturing, for every event sequence.** -/
theorem run_muted_not_capturing (s : State)
    (h : s.muted = true → s.phase ≠ .capturing) (es : List Event) :
    (run s es).muted = true → (run s es).phase ≠ .capturing := by
  induction es generalizing s with
  | nil => simpa [run] using h
  | cons e rest ih =>
    simp only [run, List.foldl_cons]
    exact ih (step s e).1 (muted_not_capturing s h e)

/-- **A stopped listener stays stopped, for every event sequence.** -/
theorem run_stopped_absorbing (s : State) (h : s.phase = .stopped) (es : List Event) :
    (run s es).phase = .stopped := by
  induction es generalizing s with
  | nil => simpa [run] using h
  | cons e rest ih =>
    simp only [run, List.foldl_cons]
    exact ih (step s e).1 (stopped_absorbing s h e)

end Keyless.Listening
