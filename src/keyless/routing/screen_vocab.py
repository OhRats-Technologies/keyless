"""Hex-inspired on-screen vocabulary extraction and ASR proper-noun repair.

Modeled after ``~/Projects/hex/src/dictation/screen_vocabulary.rs``:
collects uncommon proper nouns, brand names, and technical terms visible in
the focused window's Accessibility tree, and repairs phonetically close ASR
misspellings (e.g. ``hatzner`` -> ``Hetzner``) during dictation without
corrupting ordinary English words. Nothing is persisted or logged.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from rapidfuzz import fuzz

MAX_TERMS = 24
MIN_CHARS = 4
MAX_CHARS = 32
MIN_ACRONYM_CHARS = 2
MAX_ACRONYM_CHARS = 6

_STOPLIST = frozenset(
    {
        "recent", "sidebar", "settings", "search", "home", "file", "edit", "view",
        "window", "help", "new", "open", "save", "close", "share", "more", "today",
        "back", "forward", "reload", "refresh", "tab", "tabs", "group", "part",
        "chrome", "google", "safari", "firefox", "button", "menu", "panel", "page",
        "link", "input", "field", "history", "bookmarks", "profiles", "downloads",
        "info", "debug", "error", "warn", "todo", "fixme", "note", "trace",
        "high", "memory", "usage", "address", "desktop", "window", "application",
    }
)

_COMMON_WORDS = frozenset(
    {
        "the", "and", "for", "that", "this", "with", "from", "have", "what", "when",
        "where", "which", "there", "their", "about", "would", "could", "should",
        "other", "after", "first", "never", "these", "those", "being", "under",
        "click", "press", "type", "open", "close", "scroll", "start", "stop",
        "hello", "world", "please", "thanks", "chapter", "computer", "framework",
        "website", "video", "music", "email", "message", "notes", "folder",
        "water", "house", "paper", "table", "light", "night", "right", "might",
        "think", "thing", "going", "doing", "today", "tomorrow", "yesterday",
    }
)

_UNIT_RE = re.compile(
    r"^\d+(?:\.\d+)?(?:fps|khz|mhz|ghz|px|kb|mb|gb|tb|ms|hz|db|kw|cm|mm|km|kg|mg|ml|ns|us|ps|s|x|p|m|g|h|w|v|k|b)$",
    re.IGNORECASE,
)
_TOKEN_RE = re.compile(r"[A-Za-z][A-Za-z0-9_'-]*")


def _is_acronym(tok: str) -> bool:
    return (
        MIN_ACRONYM_CHARS <= len(tok) <= MAX_ACRONYM_CHARS
        and tok.isupper()
        and tok.isalpha()
    )


def _looks_like_term(tok: str) -> bool:
    if _UNIT_RE.match(tok):
        return False
    if _is_acronym(tok):
        return True
    # Capitalized proper noun, camelCase, PascalCase, or contains internal digits/hyphens
    has_upper = any(c.isupper() for c in tok)
    has_lower = any(c.islower() for c in tok)
    has_digit = any(c.isdigit() for c in tok)
    return (tok[0].isupper() and has_lower) or (has_upper and has_lower) or (has_digit and len(tok) >= 3)


def extract_screen_terms(labels: Iterable[str], *, max_terms: int = MAX_TERMS) -> list[str]:
    """Extract ranked uncommon proper nouns and tech terms from visible UI labels."""
    counts: dict[str, int] = {}
    canonical: dict[str, str] = {}
    order: dict[str, int] = {}
    idx = 0

    for label in labels:
        if not label:
            continue
        for m in _TOKEN_RE.finditer(label):
            tok = m.group(0).strip("'-")
            if not tok:
                continue
            low = tok.lower()
            if low in _STOPLIST or low in _COMMON_WORDS:
                continue
            min_len = MIN_ACRONYM_CHARS if _is_acronym(tok) else MIN_CHARS
            if not (min_len <= len(tok) <= MAX_CHARS):
                continue
            if not _looks_like_term(tok):
                continue
            if low not in counts:
                counts[low] = 0
                canonical[low] = tok
                order[low] = idx
                idx += 1
            counts[low] += 1

    ranked = sorted(counts.keys(), key=lambda k: (-counts[k], order[k]))
    return [canonical[k] for k in ranked[:max_terms]]


def _phonetic_skeleton(word: str) -> str:
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return ""
    w = w.replace("ph", "f").replace("ck", "k").replace("tz", "ts").replace("qu", "kw")
    head = w[0]
    body = re.sub(r"[aeiouyh]", "", w[1:])
    return head + re.sub(r"(.)\1+", r"\1", body)


def repair_text_with_vocab(text: str, vocab: Iterable[str]) -> str:
    """Repair phonetically close ASR misspellings in ``text`` using on-screen terms."""
    terms = [t for t in vocab if len(t) >= MIN_CHARS]
    if not text or not terms:
        return text

    index = [(t, t.lower(), _phonetic_skeleton(t)) for t in terms]

    def _replace(match: re.Match[str]) -> str:
        word = match.group(0)
        low = word.lower()
        if len(low) < 4 or low in _COMMON_WORDS or low in _STOPLIST:
            return word
        # Exact case-insensitive match: adopt screen casing (e.g. "hetzner" -> "Hetzner")
        for canon, t_low, _ in index:
            if low == t_low:
                return canon
        w_skel = _phonetic_skeleton(low)
        best_canon: str | None = None
        best_score = 0.0
        for canon, t_low, t_skel in index:
            if abs(len(low) - len(t_low)) > 2:
                continue
            if low[0] != t_low[0]:
                continue
            r_tok = fuzz.ratio(low, t_low)
            p_tok = fuzz.ratio(w_skel, t_skel) if (w_skel and t_skel) else 0.0
            if r_tok >= 72.0 and p_tok >= 85.0:
                score = 0.55 * r_tok + 0.45 * p_tok
                if score > best_score:
                    best_score = score
                    best_canon = canon
        return best_canon if best_canon is not None else word

    return _TOKEN_RE.sub(_replace, text)


__all__ = ["extract_screen_terms", "repair_text_with_vocab"]
