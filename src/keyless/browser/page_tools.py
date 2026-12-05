"""URL builders shared by the browser agent. No browser driver lives here."""

from __future__ import annotations

from urllib.parse import quote_plus

_NAV_PREFIXES = ("http://", "https://", "about:", "file:")


def normalize_url(url: str) -> str:
    clean = (url or "").strip()
    if not clean:
        raise ValueError("navigate requires a non-empty url")
    if not clean.startswith(_NAV_PREFIXES):
        clean = "https://" + clean
    return clean


def youtube_search_url(query: str) -> str:
    clean = (query or "").strip()
    if not clean:
        raise ValueError("search_youtube requires a non-empty query")
    return f"https://www.youtube.com/results?search_query={quote_plus(clean)}"


def web_search_url(query: str) -> str:
    clean = (query or "").strip()
    if not clean:
        raise ValueError("search_web requires a non-empty query")
    return f"https://www.google.com/search?q={quote_plus(clean)}"
