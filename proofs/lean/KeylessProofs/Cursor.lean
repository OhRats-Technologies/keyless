/-!
# Cursor ownership handoff

Mirrors `platform/macos/pointer_mode.py` and `platform/cua/agent_cursor.py`.

Two OS surfaces can draw a pointer: the hardware cursor (`system`) and the
cua-driver agent overlay (`eye`). The coordinator must leave exactly one of them
on screen and must never move the hardware pointer on its own.

The interesting part is the *ordered* handoff. Entering eye mode shows the
overlay before hiding the hardware pointer; leaving it hides the overlay before
showing the hardware pointer. The end state is legal, but the first primitive
of each handoff leaves both (or neither) surfaces visible, and if the second
primitive fails the end state is illegal. The lemmas below make that explicit:
`mode_exactlyOne` / `run_exactlyOne` prove the committed state machine, and
`hide_failure_dual` / `show_failure_none` name the failure traces.
-/

namespace Keyless.Cursor

/-- Which cursor surfaces the OS is currently drawing. -/
structure Surfaces where
  eye : Bool
  system : Bool
deriving Repr, DecidableEq

/-- The safety invariant: exactly one cursor is visible. -/
def ExactlyOne (s : Surfaces) : Prop := s.eye ≠ s.system

/-- The coordinator's two legal modes; illegal surface pairs are unrepresentable. -/
inductive Mode
  | eye
  | hardware
deriving Repr, DecidableEq

def Mode.surfaces : Mode → Surfaces
  | .eye => ⟨true, false⟩
  | .hardware => ⟨false, true⟩

theorem mode_exactlyOne (m : Mode) : ExactlyOne m.surfaces := by
  cases m <;> simp [ExactlyOne, Mode.surfaces]

theorem mode_system_false_eye (m : Mode) (h : m.surfaces.system = false) :
    m.surfaces.eye = true := by
  cases m <;> simp [Mode.surfaces] at *

/-- Primitive surface operations, in the order `pointer_mode` calls them. -/
def showEye (s : Surfaces) : Surfaces := { s with eye := true }
def hideEye (s : Surfaces) : Surfaces := { s with eye := false }
def hideSystem (s : Surfaces) : Surfaces := { s with system := false }
def showSystem (s : Surfaces) : Surfaces := { s with system := true }

/-- Entering eye mode: enable the overlay, then hide the hardware pointer. -/
def handoffToEye (s : Surfaces) : Surfaces := hideSystem (showEye s)

/-- Leaving eye mode: confirm the overlay off, then show the hardware pointer. -/
def handoffToHardware (s : Surfaces) : Surfaces := showSystem (hideEye s)

/-- **Committed handoff into eye mode** lands in the eye mode. -/
theorem handoffToEye_ok (s : Surfaces) (he : s.eye = false) (hs : s.system = true) :
    handoffToEye s = Mode.eye.surfaces := by
  cases s
  simp_all [handoffToEye, showEye, hideSystem, Mode.surfaces]

/-- **Committed handoff out of eye mode** lands in the hardware mode. -/
theorem handoffToHardware_ok (s : Surfaces) (he : s.eye = true) (hs : s.system = false) :
    handoffToHardware s = Mode.hardware.surfaces := by
  cases s
  simp_all [handoffToHardware, hideEye, showSystem, Mode.surfaces]

/-- Transient trace: after the first primitive of `handoffToEye` both cursors
are visible. This is the sub-call granularity the docstring's "synchronous"
claim hides; it is only safe if the next primitive completes. -/
theorem showEye_transient_dual (s : Surfaces) (hs : s.system = true) :
    ¬ ExactlyOne (showEye s) := by
  simp [ExactlyOne, showEye, hs]

/-- Transient trace: after the first primitive of `handoffToHardware` neither
cursor is visible. -/
theorem hideEye_transient_none (s : Surfaces) (hs : s.system = false) :
    ¬ ExactlyOne (hideEye s) := by
  simp [ExactlyOne, hideEye, hs]

/-- A handoff whose second primitive is skipped (an OS call that raised and was
swallowed by `_hide_system_cursor`) ends with two visible cursors. -/
def handoffToEyeWithFailure (hideWorks : Bool) (s : Surfaces) : Surfaces :=
  if hideWorks then handoffToEye s else showEye s

theorem hide_failure_dual (s : Surfaces) (hs : s.system = true) :
    ¬ ExactlyOne (handoffToEyeWithFailure false s) := by
  simp [handoffToEyeWithFailure, ExactlyOne, showEye, hs]

/-- Symmetrically, a failed `_show_system_cursor` on the way out leaves zero
cursors on screen. -/
def handoffToHardwareWithFailure (showWorks : Bool) (s : Surfaces) : Surfaces :=
  if showWorks then handoffToHardware s else hideEye s

theorem show_failure_none (s : Surfaces) (hs : s.system = false) :
    ¬ ExactlyOne (handoffToHardwareWithFailure false s) := by
  simp [handoffToHardwareWithFailure, ExactlyOne, hideEye, hs]

/-! ## Event-driven mode machine -/

/-- Everything `MacOSPointerVisibility` reacts to, including its gate flags. -/
inductive Event
  | start
  | stop
  | idle
  | userActivity
  | voiceDone
  | allowEye
  | disallowEye
deriving Repr, DecidableEq

/-- One transition. `allowed` is `_eye_allowed` (face present, stage down) and
`ready` is `AgentCursorOverlay.ready`. Any transition that turns or keeps the
eye on requires both; otherwise it falls back to the hardware pointer. -/
def step (allowed ready : Bool) : Mode → Event → Mode
  | _, .start => if allowed && ready then .eye else .hardware
  | _, .stop => .hardware
  | m, .idle => if allowed && ready then .eye else m
  | _, .userActivity => .hardware
  | _, .voiceDone => if allowed && ready then .eye else .hardware
  | m, .allowEye => m
  | _, .disallowEye => .hardware

def run (allowed ready : Bool) (m : Mode) (es : List Event) : Mode :=
  es.foldl (step allowed ready) m

/-- **Exactly one cursor for every event sequence.** -/
theorem run_exactlyOne (allowed ready : Bool) (m : Mode) (es : List Event) :
    ExactlyOne (run allowed ready m es).surfaces :=
  mode_exactlyOne _

/-- The hardware pointer only leaves the screen on a transition that also
enables the eye overlay, so there is no event that hides it while leaving the
eye off. -/
theorem hardware_leaves_only_with_eye (allowed ready : Bool) (m : Mode) (e : Event)
    (h : (step allowed ready m e).surfaces.system = false) :
    (step allowed ready m e).surfaces.eye = true := by
  have := mode_system_false_eye (step allowed ready m e) h
  exact this

/-! ## The hardware pointer never moves on its own -/

/-- A movement is caused either by the user or by gaze. -/
inductive Origin
  | gaze
  | user
deriving Repr, DecidableEq

structure World where
  hw : Nat
  eye : Nat
deriving Repr, DecidableEq

def applyMove (w : World) (o : Origin) (p : Nat) : World :=
  match o with
  | .gaze => { w with eye := p }
  | .user => { w with hw := p }

def trace (w : World) (es : List (Origin × Nat)) : World :=
  es.foldl (fun w e => applyMove w e.1 e.2) w

/-- **Gaze never moves the hardware pointer.** Any trace without a
user-originated move leaves `hw` where it was. -/
theorem hw_unchanged_of_no_user (w : World) (es : List (Origin × Nat))
    (h : ∀ e ∈ es, e.1 ≠ Origin.user) : (trace w es).hw = w.hw := by
  induction es generalizing w with
  | nil => rfl
  | cons e rest ih =>
    obtain ⟨o, p⟩ := e
    have hhead : o ≠ Origin.user := h (o, p) (by simp)
    have htail : ∀ x ∈ rest, x.1 ≠ Origin.user :=
      fun x hx => h x (by simp [hx])
    cases o with
    | gaze =>
        show (trace (applyMove w Origin.gaze p) rest).hw = w.hw
        rw [ih (applyMove w Origin.gaze p) htail]
        rfl
    | user => exact absurd rfl hhead

end Keyless.Cursor
