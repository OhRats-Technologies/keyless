"""Wake word matching and its one-command window."""

from __future__ import annotations

from keyless.voice.wake_word import WakeGate, strip_wake_word


def test_wake_variants_are_stripped():
    assert strip_wake_word("Hey Keyless open YouTube") == (True, "open youtube")
    assert strip_wake_word("Hey Killer, what's the weather") == (True, "what's the weather")
    assert strip_wake_word("hey key less unsubscribe from veritasium") == (
        True,
        "unsubscribe from veritasium",
    )
    assert strip_wake_word("Okay Keyless, open the docs") == (True, "open the docs")
    assert strip_wake_word("Hey Keyless") == (True, "")
    assert strip_wake_word("open youtube") == (False, "open youtube")


def test_bare_wake_opens_one_command_window():
    gate = WakeGate(enabled=True, window_s=8.0)
    first = gate.accept("hey keyless", 0.0)
    assert first.woke and not first.accepted

    command = gate.accept("unsubscribe from veritasium", 3.0)
    assert command.accepted and command.freeform
    assert command.text == "unsubscribe from veritasium"

    assert not gate.accept("open youtube", 4.0).accepted  # one command per wake


def test_window_expires():
    gate = WakeGate(enabled=True, window_s=8.0)
    gate.accept("hey keyless", 0.0)
    assert not gate.accept("open youtube", 9.0).accepted


def test_wake_with_command_dispatches_immediately():
    gate = WakeGate(enabled=True)
    decision = gate.accept("hey killer open youtube", 0.0)
    assert decision.accepted and decision.woke and decision.freeform
    assert decision.text == "open youtube"


def test_disabled_gate_passes_everything_through():
    gate = WakeGate(enabled=False)
    decision = gate.accept("open youtube", 0.0)
    assert decision.accepted and not decision.freeform
    assert decision.text == "open youtube"
