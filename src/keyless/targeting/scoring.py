"""Pure fuzzy scoring of a spoken target against canonical candidates.

One scorer serves every keyword rung: the browser DOM, the desktop
accessibility tree and the screen all report the same :class:`Candidate`, so
there is no per-source scoring copy to drift.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence

from rapidfuzz import fuzz

from keyless.gaze.candidates import Candidate

STOP_WORDS = frozenset({
    "on", "the", "a", "an", "to", "in", "into", "at", "for", "of", "my",
    "this", "that", "button", "link", "icon", "box", "field", "tab", "area",
    "says", "say", "reading", "reads", "labeled", "labelled", "called",
    "named", "with", "text", "where", "it", "place",
})

_TEXTBOX_WORDS = frozenset({
    "box", "textbox", "input", "field", "prompt", "question", "chat",
    "write", "message", "search", "bar",
})
_BUTTON_WORDS = frozenset({
    "button", "submit", "send", "icon", "run", "play", "stop", "copy",
    "close", "menu", "gear", "mic", "microphone",
})

_EDITABLE_ROLES = frozenset({
    "textbox", "searchbox", "combobox", "text", "entry", "password text",
    "spin button", "input", "textarea",
})
_BUTTON_ROLES = frozenset({
    "button", "link", "tab", "menuitem", "push button", "toggle button",
    "check box", "radio button", "menu item", "page tab",
})
#: Only tree sources carry trustworthy semantics; OCR roles describe pixels.
_TREE_SOURCES = frozenset({"dom", "ax"})

#: Gaze distance costs at most this many similarity points.
_MAX_GAZE_PENALTY = 12.0
_GAZE_PENALTY_PER_PX = 0.02


def clean_query(query: str) -> str:
    tokens = [t for t in re.split(r"\W+", query.lower()) if t and t not in STOP_WORDS]
    return " ".join(tokens) if tokens else query.lower().strip()


def similarity(query_clean: str, raw_label: str) -> float:
    """0..100 similarity between a cleaned query and one candidate label."""
    clean_label = clean_query(raw_label)
    if not query_clean or not clean_label:
        return 0.0

    q_tokens = query_clean.split()
    lbl_tokens = clean_label.split()
    clean_q_ns = query_clean.replace(" ", "")
    clean_lbl_ns = clean_label.replace(" ", "")

    exact = fuzz.ratio(query_clean, clean_label)
    short_len = min(len(query_clean), len(clean_label))
    long_len = max(1, max(len(query_clean), len(clean_label)))
    len_ratio = min(1.0, (short_len + 1) / (long_len + 1))

    if all(qt in lbl_tokens for qt in q_tokens):
        extra_words = max(0, len(lbl_tokens) - len(q_tokens))
        sim = 96.0 - min(8.0, extra_words * 1.2)
    elif len(clean_q_ns) >= 5 and clean_q_ns in clean_lbl_ns and not raw_label.endswith("?"):
        ratio_ns = len(clean_q_ns) / max(1, len(clean_lbl_ns))
        sim = 86.0 if ratio_ns >= 0.35 else 74.0
    else:
        token_sim = fuzz.token_set_ratio(query_clean, clean_label) * (0.55 + 0.45 * len_ratio)
        partial_sim = (
            fuzz.partial_ratio(query_clean, raw_label.lower()) * (0.40 + 0.60 * len_ratio)
            if len(clean_label) >= 3 or len(query_clean) <= 3
            else 0.0
        )
        sim = max(exact, token_sim, partial_sim)

    if exact >= 88.0:
        sim += 12.0
    if raw_label.endswith("?"):
        sim -= 10.0
    return sim


def _role_prior(candidate: Candidate, wants_editable: bool, wants_button: bool) -> float:
    if candidate.source not in _TREE_SOURCES:
        return 0.0
    role = candidate.role.lower()
    if wants_editable:
        return 12.0 if role in _EDITABLE_ROLES else -6.0
    if wants_button:
        return 8.0 if role in _BUTTON_ROLES else -4.0
    return 0.0


def keyword_scores(
    query: str,
    candidates: Sequence[Candidate],
    gaze: tuple[float, float],
    *,
    action: str = "click",
) -> list[tuple[float, Candidate]]:
    """Score every candidate for ``query``, best first."""
    query_clean = clean_query(query)
    if not query_clean:
        return []

    tokens = query_clean.split()
    wants_editable = action == "type_into" or any(t in _TEXTBOX_WORDS for t in tokens)
    wants_button = not wants_editable and any(t in _BUTTON_WORDS for t in tokens)

    scored: list[tuple[float, Candidate]] = []
    for candidate in candidates:
        if not candidate.text:
            continue
        score = similarity(query_clean, candidate.text.strip())
        if score <= 0.0:
            continue
        score += _role_prior(candidate, wants_editable, wants_button)
        x, y, w, h = candidate.bbox
        distance = math.hypot(x + w / 2 - gaze[0], y + h / 2 - gaze[1])
        score -= min(_MAX_GAZE_PENALTY, distance * _GAZE_PENALTY_PER_PX)
        scored.append((score, candidate))

    scored.sort(key=lambda item: item[0], reverse=True)
    return scored


__all__ = ["STOP_WORDS", "clean_query", "keyword_scores", "similarity"]
