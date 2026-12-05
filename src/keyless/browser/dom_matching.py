"""Pure matching of spoken targets to DOM elements and tabs.

No sockets, no event loop: callers inject candidates and an optional LLM picker.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from typing import Any
from urllib.parse import quote_plus

from pydantic import BaseModel, Field
from rapidfuzz import fuzz

from keyless.browser.bridge_protocol import DOMCandidate, TabInfo

logger = logging.getLogger(__name__)

TEXTBOX_INTENT_WORDS = {
    "box",
    "textbox",
    "input",
    "field",
    "prompt",
    "question",
    "ask",
    "chat",
    "write",
    "message",
    "search",
    "bar",
}
BUTTON_INTENT_WORDS = {
    "button",
    "submit",
    "send",
    "icon",
    "run",
    "play",
    "stop",
    "copy",
    "close",
    "menu",
    "gear",
    "mic",
    "microphone",
}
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

_MATCH_THRESHOLD = 74.0
_TAB_MATCH_THRESHOLD = 58.0
_INACTIVE_TAB_BONUS = 4.0


def is_query_empty(query: str) -> bool:
    return not _query_tokens(query)


def _query_tokens(query: str) -> list[str]:
    return [
        NUMBER_WORDS.get(t, t)
        for t in re.split(r"\W+", (query or "").lower())
        if t and t not in STOP_WORDS
    ]


def rank_dom_candidates(
    query: str, candidates: list[DOMCandidate]
) -> list[tuple[float, DOMCandidate]]:
    """Score every candidate for a spoken target, best first."""
    raw_tokens = _query_tokens(query)
    if not raw_tokens:
        return []

    wants_textbox = any(t in TEXTBOX_INTENT_WORDS for t in raw_tokens)
    wants_button = any(t in BUTTON_INTENT_WORDS for t in raw_tokens) and not (
        "box" in raw_tokens or "field" in raw_tokens or "input" in raw_tokens
    )
    clean_q = " ".join(raw_tokens)

    ranked: list[tuple[float, DOMCandidate]] = []
    for c in candidates:
        is_textbox_el = (
            c.role in ("textbox", "searchbox", "combobox")
            or c.tag in ("textarea", "input")
            or "textbox" in c.aliases
            or "prompt" in c.aliases
        )
        is_button_el = c.role in ("button", "link", "tab", "menuitem") or c.tag in ("button", "a")

        combined_blob = " ".join(
            [
                c.primary_label.lower(),
                c.aria_label.lower(),
                c.visible_text.lower(),
                c.icon_hints.lower(),
                c.role.lower(),
                c.tag.lower(),
                *c.aliases,
            ]
        )
        el_tokens = set(re.split(r"\W+", combined_blob)) - {""}

        matched_tokens = 0.0
        for qt in raw_tokens:
            if qt in el_tokens:
                matched_tokens += 1.0
            else:
                best_tok_sim = max(
                    (fuzz.ratio(qt, et) for et in el_tokens if len(et) >= 3),
                    default=0.0,
                )
                if best_tok_sim >= 80.0:
                    matched_tokens += best_tok_sim / 100.0

        token_recall_score = 100.0 * (matched_tokens / len(raw_tokens))

        individual_fields = [
            c.primary_label.lower(),
            c.aria_label.lower(),
            c.visible_text.lower(),
            *c.aliases,
        ]
        best_field_sim = max(
            (fuzz.token_set_ratio(clean_q, f) for f in individual_fields if f),
            default=0.0,
        )
        base_sim = max(token_recall_score, best_field_sim)

        role_bonus = 0.0
        if wants_textbox:
            role_bonus = 24.0 if is_textbox_el else -18.0
        elif wants_button:
            role_bonus = 15.0 if is_button_el else -10.0

        gaze_penalty = min(15.0, c.gaze_dist_px * 0.02)
        ranked.append((base_sim + role_bonus - gaze_penalty, c))

    # sorted() is stable, so equal scores keep the extension's proximity order.
    return sorted(ranked, key=lambda item: -item[0])


def match_dom_candidate(
    query: str,
    candidates: list[DOMCandidate],
    llm_fallback: Callable[[str, list[DOMCandidate]], DOMCandidate | None] | None = None,
) -> DOMCandidate | None:
    """Match natural phrases like 'gemini ask question box' against DOM elements."""
    if not candidates or is_query_empty(query):
        return None
    ranked = rank_dom_candidates(query, candidates)
    if ranked and ranked[0][0] >= _MATCH_THRESHOLD:
        score, best = ranked[0]
        logger.debug(
            "DOM match %r -> [%d] %r (role=%s, score=%.1f)",
            query,
            best.dom_id,
            best.primary_label,
            best.role,
            score,
        )
        return best
    if llm_fallback is not None:
        return llm_fallback(query, candidates[:25])
    return None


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
    for t in tabs:
        hay = f"{t.title} {t.url}".lower()
        sim = max(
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


class _DOMSelectionSchema(BaseModel):
    """Structured output for the text-only LLM DOM element selection fallback."""

    dom_id: int = Field(
        description="The integer dom_id of the matching HTML element, or 0 if none match."
    )


def select_with_llm(
    client: Any,
    query: str,
    candidates: list[DOMCandidate],
    model: str = "gemma4:e4b",
) -> DOMCandidate | None:
    """Ask a text-only model to pick the best DOM element for unusual descriptions."""
    lines = []
    for c in candidates:
        alias_str = ",".join(c.aliases[:6])
        lines.append(
            f"id={c.dom_id} | role={c.role} | label='{c.primary_label}' | "
            f"text='{c.visible_text[:40]}' | aliases=[{alias_str}] | gaze_dist={int(c.gaze_dist_px)}px"
        )
    dom_table = "\n".join(lines)

    try:
        resp = client.chat(
            model=model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You map a user's spoken UI target description to the matching browser DOM element. "
                        "Return JSON with dom_id (or 0 if none match)."
                    ),
                },
                {
                    "role": "user",
                    "content": (
                        f"User wants to interact with: '{query}'\n"
                        f"Interactive DOM elements on active webpage:\n{dom_table}\n"
                        "Select the matching dom_id."
                    ),
                },
            ],
            format=_DOMSelectionSchema.model_json_schema(),
            keep_alive=-1,
            think=False,
            options={"temperature": 0.0, "num_predict": 32},
        )
        raw_content = (resp.message.content or "").strip()
        if not raw_content:
            return None
        sel = _DOMSelectionSchema.model_validate_json(raw_content)
        for c in candidates:
            if c.dom_id == sel.dom_id:
                return c
    except Exception as exc:
        logger.debug("DOM LLM fallback error: %s", exc)

    return None
