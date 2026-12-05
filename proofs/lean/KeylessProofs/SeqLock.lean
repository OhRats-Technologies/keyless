/-!
# Shared-memory frame protocol (seqlock)

Mirrors `gaze/channel.py` (`SharedGazeWriter` / `SharedGazeReader`) and
`gaze/shared_memory.py`.

The writer publishes a frame with an even/odd sequence marker: it stores an odd
sequence, writes the frame, then stores the next even sequence. The reader reads
the sequence, the frame, and the sequence again, and accepts only when both
sequence reads are equal and even.

The model treats the frame as one atomic payload (`struct.pack_into` writes the
40-byte record in a single call). The proof shows the marker protocol is what
makes the read sound: if the sequence is unchanged across the read, no write
began or committed while the frame was being read, so the frame is a committed
one. An earlier reader accepted any even marker, including `seq = 0` on a freshly
zeroed segment, i.e. a frame no writer ever produced (`phantom_frame`). The
reader now also rejects `seq = 0`; `accepted_implies_written` proves that this
is enough for every writer trace starting from the zeroed segment.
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

/-- The old accept test: any even sequence marker. -/
def readAcceptsEven (w : World) : Prop := w.seq % 2 = 0

/-- The implemented accept test (`SharedGazeReader.read`): even and non-zero. -/
def readAccepts (w : World) : Prop := w.seq % 2 = 0 ∧ w.seq ≠ 0

/-- **Old counterexample.** The zeroed segment has an even marker, so the old
reader accepted a frame at `(0, 0)` that no write produced. -/
theorem phantom_frame : readAcceptsEven initial ∧ initial.written = false := by
  constructor
  · simp [readAcceptsEven, initial]
  · rfl

/-- Until the first commit the writer is either untouched or mid-way through
its first write. -/
def Fresh (w : World) : Prop :=
  w.written = false → (w.seq = 0 ∧ w.writing = false) ∨ (w.seq = 1 ∧ w.writing = true)

theorem step_fresh (w : World) (a : Action) (h : Fresh w) : Fresh (step w a) := by
  unfold Fresh at *
  cases a <;> simp only [step] <;> split <;> simp_all <;> omega

theorem run_fresh (w : World) (as : List Action) (h : Fresh w) : Fresh (run w as) := by
  induction as generalizing w with
  | nil => simpa [run] using h
  | cons a rest ih =>
    simp only [run, List.foldl_cons]
    exact ih (step w a) (step_fresh w a h)

/-- **No phantom frame.** For every writer trace from the zeroed segment, a
frame the reader accepts was committed by some write. -/
theorem accepted_implies_written (as : List Action) (h : readAccepts (run initial as)) :
    (run initial as).written = true := by
  have hf := run_fresh initial as (by simp [Fresh, initial])
  unfold readAccepts at h
  cases hw : (run initial as).written
  · rcases hf hw with ⟨h0, _⟩ | ⟨h1, _⟩ <;> omega
  · rfl

end Keyless.SeqLock
