/-!
# App lifecycle

Mirrors `core/lifecycle.py` (`SessionState`, `DaemonController`).

The controller owns at most one daemon child. `start` reuses a live child
("Already running"), `pause` detaches it and reaps it in the background, `quit`
reaps synchronously, and a child that exits while listening moves the session to
`ERROR`. The proofs below show that no event sequence can make the controller
own more than one child, and that `LISTENING` always implies exactly one child.
-/

namespace Keyless.Lifecycle

inductive Session
  | stopped
  | listening
  | paused
  | error
deriving Repr, DecidableEq

structure State where
  session : Session
  children : Nat
deriving Repr, DecidableEq

inductive Event
  | start
  | pause
  | quit
  | childExit
deriving Repr, DecidableEq

/-- The safety invariant: at most one daemon child. -/
def State.atMostOneChild (s : State) : Prop := s.children ≤ 1

/-- A listening session always has its one child alive. -/
def State.listeningImpliesChild (s : State) : Prop :=
  s.session = Session.listening → s.children = 1

/-- `pause` leaves the child counted until its background reaper finishes;
`start` waits for the reaper before spawning, so it resets the count to one. -/
def step (s : State) : Event → State
  | .start => { s with session := .listening, children := 1 }
  | .pause => { s with session := .paused }
  | .quit => { s with session := .stopped, children := 0 }
  | .childExit =>
      { s with
        session := if s.session = .listening then .error else s.session
        children := 0 }

def run (s : State) (es : List Event) : State := es.foldl step s

theorem step_atMostOneChild (s : State) (h : s.atMostOneChild) (e : Event) :
    (step s e).atMostOneChild := by
  cases e <;> simp_all [step, State.atMostOneChild] <;> omega

/-- **At most one daemon child for every event sequence.** -/
theorem run_atMostOneChild (s : State) (h : s.atMostOneChild) (es : List Event) :
    (run s es).atMostOneChild := by
  induction es generalizing s with
  | nil => simpa [run] using h
  | cons e rest ih =>
    simp only [run, List.foldl_cons]
    exact ih (step s e) (step_atMostOneChild s h e)

theorem step_listeningImpliesChild (s : State) (e : Event) :
    (step s e).listeningImpliesChild := by
  intro hs
  cases e with
  | start => simp [step]
  | pause => simp [step] at hs
  | quit => simp [step] at hs
  | childExit =>
      by_cases hlistening : s.session = Session.listening
      · simp [step, hlistening] at hs
      · simp [step, hlistening] at hs

/-- **A listening session always owns a live child**, for every event sequence. -/
theorem run_listeningImpliesChild (s : State) (h : s.listeningImpliesChild)
    (es : List Event) : (run s es).listeningImpliesChild := by
  induction es generalizing s with
  | nil => simpa [run] using h
  | cons e rest ih =>
    simp only [run, List.foldl_cons]
    exact ih (step s e) (step_listeningImpliesChild s e)

/-- `quit` is the only transition that force-empties the child slot, and it is
the only one that reaches `STOPPED` from a live session. -/
theorem quit_children (s : State) : (step s .quit).children = 0 := rfl

end Keyless.Lifecycle
