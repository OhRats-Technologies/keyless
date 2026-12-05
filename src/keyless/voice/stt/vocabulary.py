"""Hex-style spoken vocabulary: rewrite "sounds like" spellings to the real term.

Hex keeps entries of ``term`` plus the spellings a transcript may show instead,
and corrects them after transcription. The same idea fixes proper nouns that
no ASR model gets right from audio alone ("uOZone" -> "your zone").
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

VOCABULARY_PATH = Path.home() / "Library" / "Application Support" / "Keyless" / "vocabulary.json"

# Built-in terms; the JSON file above appends or overrides them.
DEFAULT_TERMS: tuple[dict, ...] = (
    {"term": "uOZone", "sounds_like": ["uo zone", "u o zone", "uoh zone", "yuho zone", "you owe zone"]},
    {"term": "uOttawa", "sounds_like": ["you ottawa", "u ottawa"]},
    {"term": "Nick Eh 30", "sounds_like": ["nikkei 30", "nikkei thirty", "nick a 30", "nick eh thirty"]},
    {"term": "Defunctland", "sounds_like": ["defunct land", "defunked land", "defunk land"]},
    {"term": "Cocomelon", "sounds_like": [
        "cocoa melon", "coco melon", "cocoa melons", "cocomelons",
        "cocomello", "cocomellow", "coke melon", "co co melon", "coocomelon",
    ]},
)


@lru_cache(maxsize=1)
def load_terms() -> tuple[dict, ...]:
    """Built-in terms plus the user's editable list (a plain string or an entry object)."""
    terms = [dict(entry) for entry in DEFAULT_TERMS]
    try:
        raw = json.loads(VOCABULARY_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return tuple(terms)
    if isinstance(raw, list):
        for entry in raw:
            if isinstance(entry, str) and entry.strip():
                terms.append({"term": entry.strip(), "sounds_like": []})
            elif isinstance(entry, dict) and str(entry.get("term", "")).strip():
                terms.append({
                    "term": str(entry["term"]).strip(),
                    "sounds_like": [str(s) for s in entry.get("sounds_like", []) if str(s).strip()],
                })
    return tuple(terms)


def correct(text: str, terms: tuple[dict, ...] | None = None) -> str:
    """Replace each "sounds like" spelling with its term, longest phrase first."""
    pairs = [
        (spoken, str(entry["term"]))
        for entry in (terms or load_terms())
        for spoken in entry.get("sounds_like", ())
        if str(spoken).strip()
    ]
    corrected = text
    for spoken, term in sorted(pairs, key=lambda pair: len(pair[0]), reverse=True):
        corrected = re.sub(rf"(?<!\w){re.escape(spoken)}(?!\w)", term, corrected, flags=re.IGNORECASE)
    return corrected
