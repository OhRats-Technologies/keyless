"""Contract tests for Hex-style on-screen vocabulary repair and domain guards."""

from __future__ import annotations

from keyless.routing.commands import Unmatched
from keyless.routing.executor import _resolve_web_url
from keyless.routing.parsing import parse_command
from keyless.routing.screen_vocab import extract_screen_terms, repair_text_with_vocab


def test_extract_screen_terms_keeps_proper_nouns_and_filters_ui_noise() -> None:
    labels = [
        "[Hetzner] Ignition > Deployment | Coolify - Part of group Chrome form filling",
        "LiquidAI/d1-2B · Hugging Face",
        "Settings",
        "Sidebar",
        "Reload",
        "1080p 60fps 100ms",
    ]
    terms = extract_screen_terms(labels)
    assert "Hetzner" in terms
    assert "Coolify" in terms
    assert "LiquidAI" in terms
    assert "Settings" not in terms
    assert "Sidebar" not in terms
    assert "1080p" not in terms


def test_repair_text_with_vocab_fixes_asr_proper_nouns_without_corrupting_english() -> None:
    vocab = ["Hetzner", "Coolify", "Keyless", "Cluely"]
    assert repair_text_with_vocab("deploy this on hatzner with coolify", vocab) == (
        "deploy this on Hetzner with Coolify"
    )
    assert repair_text_with_vocab("open hatner dashboard", vocab) == "open Hetzner dashboard"
    # Ordinary English words stay untouched
    assert repair_text_with_vocab("hello world chapter one", vocab) == "hello world chapter one"


def test_abbreviations_like_us_are_not_treated_as_web_domains() -> None:
    assert _resolve_web_url("U.S") is None
    assert _resolve_web_url("u.s.") is None
    assert _resolve_web_url("reddit.com") == "https://reddit.com"
    assert isinstance(parse_command("Open the U.S."), Unmatched)
