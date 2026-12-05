"""Deterministic English hesitation and conversational wrapper stripping.

Modeled after Hex's ``filler_words.rs``: whole-word hesitations (``um``,
``umm``, ``uh``, ``uhh``, ``erm``, ``er``, ``ah``) are removed without
touching real words (``umbrella``, ``error``, ``ahead``, ``uh-huh``, ``ER``),
closing up surrounding whitespace/commas and transferring sentence-start
capitalization. Conversational command wrappers (``hey``, ``okay``, ``like``,
``just``, ``actually``, ``wait``, ``can you``, trailing ``please``/``thanks``)
are stripped while preserving dots and casing for domains and dictation.
"""

from __future__ import annotations

import re

from keyless.config.vocabulary import DEFAULT_VOCABULARY

_FILLER_VOCAB = DEFAULT_VOCABULARY.filler
_HESITATIONS = _FILLER_VOCAB.hesitations


def _alt_pattern(phrases: tuple[str, ...]) -> str:
    return "|".join(re.escape(p) for p in sorted(phrases, key=len, reverse=True))


_LEADING_WRAPPERS_RE = re.compile(
    rf"^(?:(?:{_alt_pattern(_FILLER_VOCAB.leading_wrappers)})(?:[\s,.:;!?]+|$))+",
    re.IGNORECASE,
)

_TRAILING_POLITENESS_RE = re.compile(
    rf"(?:[\s,]+(?:{_alt_pattern(_FILLER_VOCAB.trailing_politeness)}))+[\s.!?]*$",
    re.IGNORECASE,
)


def _joins_word(ch: str) -> bool:
    return ch.isalnum() or ch in ("-", "'", "\u2019")


def _filler_end(text: str, start: int) -> int | None:
    if start > 0 and _joins_word(text[start - 1]):
        return None
    n = len(text)
    for word in _HESITATIONS:
        end = start + len(word)
        if end > n:
            continue
        seg = text[start:end]
        # Match lowercase or Title-case only (preserve all-caps acronyms like "ER").
        if seg == word or (seg[0] == word[0].upper() and seg[1:] == word[1:]):
            if end == n or not _joins_word(text[end]):
                return end
    return None


def strip_hesitations(text: str) -> str:
    """Remove standalone English hesitation words while preserving real words."""
    if not text:
        return ""
    out: list[str] = []
    removed = False
    capitalize = False
    i = 0
    n = len(text)
    while i < n:
        end = _filler_end(text, i)
        if end is not None:
            while out and out[-1] in (" ", "\t"):
                out.pop()
            if not removed:
                at_start = not out or out[-1] in ("\n", ".", "!", "?")
                capitalize = text[i].isupper() and at_start
            i = end
            while i < n and text[i] in (" ", "\t"):
                i += 1
            if i < n and text[i] in (",", "\u2026"):
                i += 1
            elif text[i : i + 3] == "...":
                i += 3
            removed = True
            continue
        ch = text[i]
        i += 1
        if removed:
            if ch in (" ", "\t"):
                continue
            if ch == "\n":
                removed = False
                capitalize = False
                out.append(ch)
                continue
            if ch in (".", "!", "?", ",") and (not out or out[-1] == "\n"):
                continue
            removed = False
            if ch in (".", ",", ";", ":", "!", "?", ")", "]", "}"):
                while out and out[-1] == ",":
                    out.pop()
                capitalize = False
            else:
                if out and out[-1] not in (" ", "\t", "\n", "(", "[", "{"):
                    out.append(" ")
                if capitalize:
                    ch = ch.upper()
                    capitalize = False
        out.append(ch)
    if removed:
        while out and out[-1] in (" ", "\t", ","):
            out.pop()
    return "".join(out).strip()


def strip_command_wrappers(text: str) -> str:
    """Strip hesitations plus leading/trailing conversational wrappers."""
    cleaned = strip_hesitations(text).strip()
    if not cleaned:
        return ""
    prev = None
    while prev != cleaned:
        prev = cleaned
        cleaned = _LEADING_WRAPPERS_RE.sub("", cleaned).strip()
        cleaned = strip_hesitations(cleaned).strip()
    # Keep trailing punctuation if present after stripping trailing politeness
    had_q = cleaned.endswith("?")
    cleaned = _TRAILING_POLITENESS_RE.sub("", cleaned).strip()
    if had_q and cleaned and not cleaned.endswith("?"):
        cleaned += "?"
    return cleaned


__all__ = ["strip_command_wrappers", "strip_hesitations"]
