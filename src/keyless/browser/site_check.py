"""Check that a guessed URL is the site the user named, before the browser goes there."""

from __future__ import annotations

import asyncio
import re
import ssl
import urllib.error
import urllib.request
from urllib.parse import urlparse


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def _fetch_title(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 Keyless"})
    with urllib.request.urlopen(req, timeout=5) as resp:
        html = resp.read(60000).decode("utf-8", "ignore")
    m = re.search(r"<title[^>]*>(.*?)</title>", html, re.IGNORECASE | re.DOTALL)
    return re.sub(r"\s+", " ", m.group(1)).strip() if m else ""


async def mismatch(url: str, name: str) -> str:
    """'' when the page plausibly is `name`; else a short reason the agent can act on.

    Network trouble is not a mismatch: an offline check must never block the user.
    """
    if not name:
        return ""
    host = urlparse(url if "//" in url else f"https://{url}").hostname or ""
    try:
        title = await asyncio.to_thread(_fetch_title, url if "//" in url else f"https://{url}")
    except urllib.error.URLError as exc:
        if isinstance(exc.reason, ssl.SSLCertVerificationError):
            return f"{host} has an invalid certificate, so it is not the real '{name}'"
        return ""
    except Exception:
        return ""
    wanted = _norm(name)
    haystack = _norm(host + " " + title)
    if wanted and wanted in haystack:
        return ""
    return f"{host} is titled '{title[:60]}', not '{name}'"
