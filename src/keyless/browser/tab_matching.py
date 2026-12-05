"""Pure matching of spoken tab names and URLs.

No sockets, no event loop.
"""

from __future__ import annotations

import re
from urllib.parse import quote_plus

from rapidfuzz import fuzz

from keyless.browser.bridge_protocol import TabInfo

STOP_WORDS = {
    "on",
    "the",
    "a",
    "an",
    "to",
    "in",
    "into",
    "at",
    "for",
    "of",
    "my",
    "this",
    "that",
    "says",
    "say",
    "reading",
    "reads",
    "labeled",
    "labelled",
    "called",
    "named",
    "with",
    "text",
    "where",
    "it",
    "place",
}

NUMBER_WORDS: dict[str, str] = {
    "one": "1",
    "first": "1",
    "1st": "1",
    "two": "2",
    "second": "2",
    "2nd": "2",
    "three": "3",
    "third": "3",
    "3rd": "3",
    "four": "4",
    "fourth": "4",
    "4th": "4",
    "five": "5",
    "fifth": "5",
    "5th": "5",
    "six": "6",
    "sixth": "6",
    "6th": "6",
    "seven": "7",
    "seventh": "7",
    "7th": "7",
    "eight": "8",
    "eighth": "8",
    "8th": "8",
    "nine": "9",
    "ninth": "9",
    "9th": "9",
    "ten": "10",
    "tenth": "10",
    "10th": "10",
    "eleven": "11",
    "eleventh": "11",
    "11th": "11",
    "twelve": "12",
    "twelfth": "12",
    "12th": "12",
}

_TAB_MATCH_THRESHOLD = 58.0
_INACTIVE_TAB_BONUS = 4.0


def _query_tokens(query: str) -> list[str]:
    return [
        NUMBER_WORDS.get(t, t)
        for t in re.split(r"\W+", (query or "").lower())
        if t and t not in STOP_WORDS
    ]


def resolve_tab_url(query_or_url: str | None) -> str | None:
    if not query_or_url:
        return None
    q = query_or_url.strip()
    if not q:
        return None
    if re.match(r"^https?://", q, flags=re.IGNORECASE):
        return q
    if " " not in q and "." in q:
        return f"https://{q}"
    return f"https://www.google.com/search?q={quote_plus(q)}"


def resolve_tab(tabs: list[TabInfo], target: str) -> TabInfo | None:
    """Pick a tab by 'last', ordinal ('2', 'second'), or fuzzy title/URL query."""
    if not tabs:
        return None
    clean = (target or "").strip().lower()
    if clean == "last":
        return tabs[-1]
    ordinal = NUMBER_WORDS.get(clean)
    if ordinal is None and clean.isdigit():
        ordinal = clean
    if ordinal is not None:
        idx = int(ordinal) - 1
        active_win = next((t.window_id for t in tabs if t.active), tabs[0].window_id)
        win_tabs = sorted([t for t in tabs if t.window_id == active_win], key=lambda t: t.index)
        return win_tabs[idx] if 0 <= idx < len(win_tabs) else None

    best_score = 0.0
    chosen: TabInfo | None = None
    squashed = re.sub(r"[^a-z0-9]", "", clean)
    for t in tabs:
        hay = f"{t.title} {t.url}".lower()
        # Speech splits or pluralises names ("open codes" for "OpenCode").
        compact = re.sub(r"[^a-z0-9]", "", hay)
        joined = max(
            (100.0 for q in {squashed, squashed.rstrip("s")} if len(q) >= 4 and q in compact),
            default=0.0,
        )
        sim = max(
            joined,
            fuzz.token_set_ratio(clean, hay),
            fuzz.partial_ratio(clean, t.title.lower()) if t.title else 0.0,
            fuzz.partial_ratio(clean, t.url.lower()) if t.url else 0.0,
        )
        # Slight preference for inactive tabs when switching
        if not t.active:
            sim += _INACTIVE_TAB_BONUS
        if sim > best_score:
            best_score = sim
            chosen = t
    return chosen if best_score >= _TAB_MATCH_THRESHOLD else None
