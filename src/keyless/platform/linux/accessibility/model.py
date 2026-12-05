"""AT-SPI widget model: roles, query tokens, deterministic fuzzy scoring."""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

try:
    from rapidfuzz import fuzz as _rf_fuzz
except ImportError:  # pragma: no cover - optional accelerator
    _rf_fuzz = None


@dataclass
class DesktopAccessibleNode:
    """Interactive widget discovered via AT-SPI2."""

    node_id: str
    role: str
    name: str
    description: str
    cx: int
    cy: int
    w: int
    h: int
    is_editable: bool = False
    is_clickable: bool = True
    aliases: list[str] = field(default_factory=list)
    ordinal: int = 0


STOP_WORDS = frozenset({
    "the", "a", "an", "on", "in", "into", "to", "at", "for", "of",
    "button", "btn", "icon", "tab", "menu", "item", "box", "field", "bar",
    "window", "app", "click", "press", "tap", "select", "open",
})

NUMBER_WORDS = {
    "one": "1", "first": "1", "1st": "1",
    "two": "2", "second": "2", "2nd": "2",
    "three": "3", "third": "3", "3rd": "3",
    "four": "4", "fourth": "4", "4th": "4",
    "five": "5", "fifth": "5", "5th": "5",
    "six": "6", "sixth": "6", "6th": "6",
    "seven": "7", "seventh": "7", "7th": "7",
    "eight": "8", "eighth": "8", "8th": "8",
    "nine": "9", "ninth": "9", "9th": "9",
    "ten": "10", "tenth": "10", "10th": "10",
    "eleven": "11", "eleventh": "11", "11th": "11",
    "twelve": "12", "twelfth": "12", "12th": "12",
}

ORDINAL_WORDS = (
    "first", "second", "third", "fourth", "fifth", "sixth",
    "seventh", "eighth", "ninth", "tenth", "eleventh", "twelfth",
)

INTERACTIVE_ROLES = frozenset({
    "push button", "toggle button", "check box", "radio button", "menu item",
    "check menu item", "radio menu item", "menu", "page tab", "combo box",
    "text", "entry", "password text", "spin button", "link", "list item",
    "tree item", "icon", "slider",
})

EDITABLE_ROLES = frozenset({"text", "entry", "password text", "combo box", "spin button"})

LIST_OR_MENU_ROLES = frozenset(
    {"list item", "tree item", "menu item", "check menu item", "radio menu item", "icon"}
)

DEFAULT_MATCH_THRESHOLD = 78.0


def fuzzy_ratio(a: str, b: str) -> float:
    """0..100 similarity; rapidfuzz when installed, stdlib otherwise."""
    if not a or not b:
        return 0.0
    if _rf_fuzz is not None:
        return float(max(_rf_fuzz.token_set_ratio(a, b), _rf_fuzz.partial_ratio(a, b)))
    return difflib.SequenceMatcher(None, a, b).ratio() * 100.0


def query_tokens(query: str) -> list[str]:
    return [
        NUMBER_WORDS.get(token, token)
        for token in re.split(r"\W+", query.lower())
        if token and token not in STOP_WORDS
    ]


def normalized_query(query: str) -> str:
    return " ".join(query_tokens(query))


def match_node(
    candidates: list[DesktopAccessibleNode],
    query: str,
    *,
    action: str = "click",
    gaze_x: float | None = None,
    gaze_y: float | None = None,
    threshold: float = DEFAULT_MATCH_THRESHOLD,
) -> DesktopAccessibleNode | None:
    """Return the best widget for ``query`` or None when nothing clears ``threshold``."""
    normalized = normalized_query(query)
    if not candidates or not normalized:
        return None

    best_node: DesktopAccessibleNode | None = None
    best_score = -1.0
    for node in candidates:
        alias_pool = list(node.aliases)
        for label in (node.name, node.description):
            lowered = label.lower()
            if lowered and lowered not in alias_pool:
                alias_pool.append(lowered)
        if node.is_editable:
            alias_pool.extend(["search", "search bar", "input", "text box"])

        node_best = max(
            (100.0 if alias == normalized else fuzzy_ratio(normalized, alias))
            for alias in alias_pool
            if alias
        ) if alias_pool else 0.0

        if node_best < threshold:
            continue

        combined = node_best
        if action == "type" and node.is_editable:
            combined += 8.0
        if gaze_x is not None and gaze_y is not None:
            distance = ((node.cx - gaze_x) ** 2 + (node.cy - gaze_y) ** 2) ** 0.5
            combined += max(0.0, 10.0 - distance / 80.0)

        if combined > best_score:
            best_score = combined
            best_node = node

    return best_node


__all__ = [
    "DEFAULT_MATCH_THRESHOLD",
    "DesktopAccessibleNode",
    "EDITABLE_ROLES",
    "INTERACTIVE_ROLES",
    "LIST_OR_MENU_ROLES",
    "ORDINAL_WORDS",
    "fuzzy_ratio",
    "match_node",
    "normalized_query",
    "query_tokens",
]
