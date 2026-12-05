/-!
# Shared-memory frame protocol (seqlock)

Mirrors `ipc/state.py` (`SharedGazeWriter` / `SharedGazeReader`) and
`gaze/shared_memory.py`.

The writer publishes a frame with an even/odd sequence marker: it stores an odd
sequence, writes the frame, then stores the next even sequence. The reader reads
the sequence, the frame, and the sequence again, and accepts only when both
sequence reads are equal and even.

The model treats the frame as one atomic payload (`struct.pack_into` writes the
32-byte record in a single call). The proof shows the marker protocol is what
makes the read sound: if the sequence is unchanged across the read, no write
began or committed while the frame was being read, so the frame is a committed
one. It also exposes the one assumption the implementation does *not* check:
`seq = 0` on a freshly zeroed segment is even, so the reader accepts a frame
that no writer ever produced. `phantom_frame` names that trace.
-/

namespace Keyless.SeqLock

structure World where
  seq : Nat
  frame : Nat
  pending : Nat
  writing : Bool
  written : Bool
deriving Repr, DecidableEq

inductive Action
  | begin (v : Nat)
  | writeData
  | commit
deriving Repr, DecidableEq

/-- Writer steps mirror the four memory operations in `SharedGazeWriter.write`. -/
def step (w : World) : Action → World
  | .begin v =>
      if w.writing then w
      else { w with seq := w.seq + 1, pending := v, writing := true }
  | .writeData => if w.writing then { w with frame := w.pending } else w
  | .commit =>
      if w.writing then
        { w with seq := w.seq + 1, writing := false, written := true }
      else w

def run (w : World) (as : List Action) : World := as.foldl step w

/-- The zeroed segment a reader can attach to before any write. -/
def initial : World := ⟨0, 0, 0, false, false⟩

theorem step_seq_ge (w : World) (a : Action) : w.seq ≤ (step w a).seq := by
  cases a <;> simp only [step] <;> split <;> simp <;> omega

/-- The sequence marker never moves backwards. -/
theorem run_seq_ge (w : World) (as : List Action) : w.seq ≤ (run w as).seq := by
  induction as generalizing w with
  | nil => simp [run]
  | cons a rest ih =>
    simp only [run, List.foldl_cons]
    exact Nat.le_trans (step_seq_ge w a) (ih (step w a))

/-- From a committed (not-writing) state, one step either advances the sequence
or leaves the sequence, the frame and the committed state untouched. -/
theorem step_stable (w : World) (a : Action) (h : w.writing = false) :
    (step w a).seq = w.seq + 1 ∨
      ((step w a).seq = w.seq ∧ (step w a).frame = w.frame ∧
        (step w a).writing = false) := by
  cases a <;> simp only [step] <;> split <;> simp_all

/-- **No torn frame.** If the sequence read before and after the frame is the
same, the frame the reader sees is exactly the frame at the stable state; no
write overlapped the read. -/
theorem run_frame_of_seq_eq (w : World) (as : List Action)
    (hstable : w.writing = false) (hseq : (run w as).seq = w.seq) :
    (run w as).frame = w.frame := by
  induction as generalizing w with
  | nil => rfl
  | cons a rest ih =>
    simp only [run, List.foldl_cons] at hseq ⊢
    rcases step_stable w a hstable with hinc | ⟨hseq', hframe, hwriting⟩
    · have hrunseq : (run (step w a) rest).seq = w.seq := hseq
      have hmono := run_seq_ge (step w a) rest
      omega
    · have hrunseq : (run (step w a) rest).seq = w.seq := hseq
      have hseq'' : (run (step w a) rest).seq = (step w a).seq :=
        hrunseq.trans hseq'.symm
      have := ih (step w a) hwriting hseq''
      change (run (step w a) rest).frame = w.frame
      rw [this, hframe]

/-- The reader's contract, stated over the two sequence reads: when the marker
is unchanged and even, the returned frame is the committed one. -/
theorem reader_no_tear (w w' : World) (as : List Action)
    (hstable : w.writing = false) (hw' : w' = run w as)
    (hseq : w'.seq = w.seq) : w'.frame = w.frame := by
  subst hw'
  exact run_frame_of_seq_eq w as hstable hseq

/-- The implemented accept test: an even sequence marker. It does not check
that a writer ever committed. -/
def readAccepts (w : World) : Prop := w.seq % 2 = 0

/-- The sound accept test: committed and stable. -/
def readSound (w : World) : Prop := w.written = true ∧ w.seq % 2 = 0

/-- **Counterexample trace.** The zeroed segment has an even sequence, so the
implemented reader accepts it as a frame at `(0, 0)` although no write
completed. A reader attached before the publisher writes therefore observes a
frame that never existed. -/
theorem phantom_frame : readAccepts initial ∧ initial.written = false := by
  constructor
  · simp [readAccepts, initial]
  · rfl

/-- A reader that required `written` would reject the same segment. -/
theorem sound_reader_rejects_initial : ¬ readSound initial := by
  simp [readSound, initial]

end Keyless.SeqLock
