"""Deterministic browser skills and the points where the harness self-corrects.

The planner is a small model. Measured: it *ranks* candidates at 0.96 but
*invents* URLs at 0.28, deterministically. So the model never produces a URL.
A named site is resolved by the user's own Google, in the user's tab: Google
does the recall and the ranking, code strips ads and requires the spoken name
to appear in the result title.

Hook points, in loop order:

    pre_observe  curate()            strip ads, cap elements
    resolve      resolve_open()      Google in the user's browser
    pre_act      action_sig          block repeats of failed or looping actions
    post_act     classify()          typed failure taxonomy -> correction()
    dead_end     dead_end()          sign-in wall / captcha / out of stock
    recover      recovery_options()  menu ordered by measured success
    landed       landed()            confirm the click reached the named site

Every function is pure except resolve_open/landed, which only use the
BrowserSurface verbs the agent already has, so they work through the
WebExtension bridge on the user's own Chrome.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path
from dataclasses import dataclass
from difflib import SequenceMatcher

from keyless.browser.agent_prompt import site_name
from urllib.parse import quote_plus

from keyless.browser.page_tools import web_search_url

# In-site search paths, used only when the caller already knows the domain.
SEARCH_PATHS: dict[str, str] = {
    "youtube.com": "https://www.youtube.com/results?search_query={q}",
    "github.com": "https://github.com/search?q={q}",
    "amazon.com": "https://www.amazon.com/s?k={q}",
    "wikipedia.org": "https://en.wikipedia.org/w/index.php?search={q}",
    "stackoverflow.com": "https://stackoverflow.com/search?q={q}",
    "reddit.com": "https://www.reddit.com/search/?q={q}",
    "npmjs.com": "https://www.npmjs.com/search?q={q}",
    "pypi.org": "https://pypi.org/search/?q={q}",
    "arxiv.org": "https://arxiv.org/search/?query={q}&searchtype=all",
}

_ELEMENT_RE = re.compile(
    r'^\s*\[(?P<ref>e\w+)\]\s+(?P<role>[a-z_]+)\s+"(?P<label>.*?)"(?P<rest>.*)$', re.MULTILINE
)
_AD_RE = re.compile(r"(?:^|[\s\-–—])ads?(?:[\s\-–—:]|$)|advertis|sponsored|promoted", re.I)
_CAPTCHA_RE = re.compile(r"captcha|verify (?:that )?you are (?:a )?human|unusual traffic", re.I)
_SIGNIN_TITLE_RE = re.compile(r"^\s*(?:sign|log)\s*in\b", re.I)
_SIGNIN_BUTTON_RE = re.compile(r'button\s+"(?:sign|log)\s*in"', re.I)
_PASSWORD_RE = re.compile(r'textbox\s+"(?:password|passcode)"', re.I)
_OUT_OF_STOCK_RE = re.compile(r"out of stock|sold out|currently unavailable", re.I)
_AUTH_GOAL_RE = re.compile(r"\b(?:sign|log)\s*in\b|password|log in", re.I)
_BUY_GOAL_RE = re.compile(r"\badd\b[^\n]{0,24}\bto cart\b|\b(?:buy|purchase|check ?out|checkout)\b", re.I)
_BLOCK_RE = re.compile(
    r"unusual traffic|our systems have detected|google\.com/sorry|before you continue|"
    r"captcha|verify (?:that )?you are (?:a )?human",
    re.I,
)

_MIN_MATCH = 0.72
_LINK_ROLES = frozenset({"link", "a"})  # ARIA role, or the extension's tag fallback
_SEARCH_HOSTS = ("google.", "bing.", "duckduckgo.")
_SEARCH_INTENT_RE = re.compile(r"\b(?:search|google|look up|look for|find)\b", re.I)


def is_search_page(url: str) -> bool:
    text = url or ""
    return "/search" in text and any(host in text for host in _SEARCH_HOSTS)


def wants_search(goal: str) -> bool:
    return bool(_SEARCH_INTENT_RE.search(goal or ""))


def norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (text or "").lower())


def host_of(url: str) -> str:
    m = re.match(r"^(?:[a-z]+://)?([^/?#]+)", (url or "").strip(), re.I)
    host = (m.group(1) if m else "").lower().split("@")[-1].split(":")[0]
    return host[4:] if host.startswith("www.") else host


_SEARCH_SITE_NAMES: dict[str, str] = {
    "you tube": "youtube.com", "youtube": "youtube.com",
    "github": "github.com", "get hub": "github.com",
    "stack overflow": "stackoverflow.com", "stackoverflow": "stackoverflow.com",
    "wikipedia": "wikipedia.org", "amazon": "amazon.com", "reddit": "reddit.com",
    "npm": "npmjs.com", "pypi": "pypi.org", "arxiv": "arxiv.org",
}


def _site_pattern(name: str) -> re.Pattern:
    return re.compile(r"\s*".join(re.escape(part) for part in name.split()), re.I)


def search_url_for(query: str) -> str:
    """Google, unless the query names a site whose own search we can open.

    "YouTube Cocomelon" and "Cocomelon YouTube" both search YouTube, so the
    model does not have to know which tool maps to which engine.
    """
    text = (query or "").strip()
    for name in sorted(_SEARCH_SITE_NAMES, key=len, reverse=True):
        match = _site_pattern(name).search(text)
        if match is None:
            continue
        cleaned = (text[: match.start()] + " " + text[match.end():]).strip(" -")
        template = SEARCH_PATHS.get(_SEARCH_SITE_NAMES[name])
        if cleaned and template:
            return template.format(q=quote_plus(cleaned))
    return web_search_url(text)


def site_search_url(site: str, query: str) -> str:
    """In-site search when the caller gave a known domain; else just Google it."""
    host = host_of(site) if "." in (site or "") else ""
    template = SEARCH_PATHS.get(host)
    if template:
        return template.format(q=query.strip().replace(" ", "+"))
    joined = f"{site} {query}".strip()
    return web_search_url(joined)


# ---------------------------------------------------------------- observation curation

def curate(manifest: str, limit: int = 32) -> str:
    """Drop ad rows and cap the element list; the measured context cliff sits near 160."""
    out: list[str] = []
    kept = 0
    for line in (manifest or "").splitlines():
        m = _ELEMENT_RE.match(line)
        if m is None:
            out.append(line)
            continue
        if _AD_RE.search(m.group("label")) or kept >= limit:
            continue
        out.append(line)
        kept += 1
    return "\n".join(out)


def elements(manifest: str) -> list[tuple[str, str, str]]:
    return [(m.group("ref"), m.group("role"), m.group("label")) for m in _ELEMENT_RE.finditer(manifest or "")]


def organic_results(manifest: str) -> list[tuple[str, str]]:
    """(ref, label) for visible links that are not ads, in Google's order."""
    return [(ref, label) for ref, role, label in elements(manifest)
            if role in _LINK_ROLES and not _AD_RE.search(label)]


def name_score(name: str, label: str) -> float:
    target, text = norm(name), norm(label)
    if not target or not text:
        return 0.0
    if target in text:
        return 1.0
    return SequenceMatcher(None, target, text[: max(len(target) + 6, 14)]).ratio()


def pick_result(manifest: str, name: str) -> tuple[str, str, bool]:
    """Google's first organic result whose title matches the spoken name.

    Order is Google's; the title is only a veto. (ref, label, found).
    """
    for ref, label in organic_results(manifest):
        if name_score(name, label) >= _MIN_MATCH:
            return ref, label, True
    return "", "", False


_NAV_LABELS = frozenset({
    "home", "shorts", "subscriptions", "you", "history", "trending",
    "music", "gaming", "news", "sports", "library", "settings", "sign in",
})


_DURATION_RE = re.compile(
    r"\b\d+\s+(?:second|minute|hour)s?\b|\b\d{1,2}:\d{2}\b", re.IGNORECASE
)

_STOP_WORDS = frozenset({
    "a", "an", "the", "of", "him", "her", "them", "video", "videos",
    "on", "in", "it", "and", "watch", "play", "playing", "youtube",
})


def _token_score(query: str, label: str) -> float:
    wanted = [t for t in re.findall(r"[a-z0-9]+", (query or "").lower())
              if t not in _STOP_WORDS]
    if not wanted:
        return 0.0
    text = (label or "").lower()
    return sum(1 for token in wanted if token in text) / len(wanted)


def pick_video(
    manifest: str,
    query: str,
    exclude: set[str] | None = None,
    exclude_labels: set[str] | None = None,
) -> tuple[str, str]:
    """(ref, label) for the video whose title best matches what to play."""
    skip_refs = exclude or set()
    skip_labels = exclude_labels or set()
    best_ref, best_label, best_score = "", "", 0.0
    for ref, label in organic_results(manifest):
        stripped = label.strip()
        if ref in skip_refs or stripped in skip_labels or norm(label) in _NAV_LABELS:
            continue
        low = stripped.lower()
        if "subscribers" in low or low.startswith(("@", "go to channel")):
            continue  # a channel card, not a video
        if " " not in stripped and len(stripped) < 30:
            continue  # a channel or shelf name
        if _DURATION_RE.search(label):
            return ref, label  # the first video in YouTube's order
        score = max(name_score(query, label), _token_score(query, label))
        if len(label) > 24:
            score += 0.05  # a video title, not a channel name
        if score > best_score:
            best_ref, best_label, best_score = ref, label, score
    return (best_ref, best_label) if best_score >= 0.6 else ("", "")


def pick_control(manifest: str, include: str, exclude: str = "") -> tuple[str, str]:
    """(ref, label) for the first control whose label matches include/exclude."""
    want = re.compile(include, re.IGNORECASE)
    skip = re.compile(exclude, re.IGNORECASE) if exclude else None
    for ref, _role, label in elements(manifest):
        if want.search(label) and not (skip and skip.search(label)):
            return ref, label
    return "", ""


def view_mode_engaged(manifest: str, mode: str) -> bool:
    """True when the player shows the exit/default control for that mode."""
    if "theater" in mode:
        return bool(pick_control(manifest, r"default\s+view|exit\s+theat(?:er|re)")[0])
    return bool(pick_control(manifest, r"exit\s+full\s*screen")[0])


RUNTIME_SKILLS_DIR = Path(__file__).with_name("runtime_skills")
_FRONTMATTER = re.compile(r"^---\s*\n(.*?)\n---\s*\n(.*)$", re.DOTALL)


def runtime_skill_catalog() -> list[dict[str, str]]:
    skills = []
    for path in sorted(RUNTIME_SKILLS_DIR.glob("*/SKILL.md")):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        meta = _FRONTMATTER.match(text)
        header = meta.group(1) if meta else ""
        name = re.search(r"^name:\s*(.+)$", header, re.M)
        desc = re.search(r"^description:\s*(.+)$", header, re.M)
        skills.append({
            "name": (name.group(1) if name else path.parent.name).strip(),
            "description": (desc.group(1) if desc else "").strip()[:160],
            "path": str(path),
        })
    return skills


def read_runtime_skill(name: str) -> str:
    wanted = norm(name)
    for path in sorted(RUNTIME_SKILLS_DIR.glob("*/SKILL.md")):
        if norm(path.parent.name) != wanted:
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            break
        meta = _FRONTMATTER.match(text)
        return (meta.group(2) if meta else text).strip()[:1500]
    return f"No runtime skill named {name!r}."


def candidate_titles(manifest: str, k: int = 3) -> list[str]:
    return [label for _, label in organic_results(manifest)[:k]]


# ---------------------------------------------------------------- resolution

@dataclass
class Resolution:
    action: dict | None
    candidates: list[str]
    via: str  # "google" | "none"
    observation: object | None = None
    blocked: str = ""  # "captcha" | "consent" | "not_found"
    query: str = ""


async def _settle(surface, attempts: int = 8) -> object:
    """Observe until results appear, bounded to ~2s: a new tab may not have loaded yet."""
    obs = await surface.observe()
    for _ in range(attempts):
        url = getattr(obs, "url", "") or ""
        loaded = url and not url.startswith(("about:", "chrome://", "edge://"))
        if loaded and organic_results(getattr(obs, "manifest", "")):
            return obs
        await asyncio.sleep(0.25)
        obs = await surface.observe()
    return obs


async def resolve_open(goal: str, surface, *, new_tab: bool = False) -> Resolution:
    """Resolve "open <name>" by Googling it in the user's browser. No URL from the model."""
    name = site_name(goal)
    query = name or goal
    url = web_search_url(query)
    if new_tab:
        await surface.new_tab(url)
    else:
        await surface.navigate(url)
    obs = await _settle(surface)
    blocked = search_blocked(obs)
    if blocked:
        return Resolution(action=None, candidates=[], via="google", observation=obs,
                          blocked=blocked, query=query)
    ref, label, found = pick_result(obs.manifest, name)
    if found:
        return Resolution(
            action={"tool": "click", "ref": ref, "text": label,
                    "thought": f"Google's top result for {name} is {label}."},
            candidates=[], via="google", observation=obs, query=query,
        )
    # Nothing matched: never let the model click a result page blind. Ask instead.
    return Resolution(action=None, candidates=candidate_titles(obs.manifest),
                      via="google", observation=obs, blocked="not_found", query=query)


def split_open_goals(goal: str) -> list[str]:
    """'go to A and go to B' -> two open-goals the harness can resolve in turn."""
    parts = re.split(r"\s+(?:and then|then|and)\s+", (goal or "").strip(" .!?"), flags=re.I)
    if len(parts) < 2 or not all(re.match(r"^(?:open|go to|launch|visit|show me)\b", p, re.I) for p in parts):
        return []
    return parts


def search_blocked(obs) -> str:
    """Why the search engine refused to answer ("" when it did)."""
    url = getattr(obs, "url", "") or ""
    title = getattr(obs, "title", "") or ""
    if "google.com/sorry" in url:
        return "captcha"
    if re.search(r"before you continue|consent", title, re.I):
        return "consent"
    if _BLOCK_RE.search(f"{title}\n{getattr(obs, 'manifest', '')}"):
        return "captcha"
    return ""


def landed(obs, goal: str) -> bool:
    """True when the freshly observed page plausibly is the site the goal named."""
    url = getattr(obs, "url", "") or ""
    if "/search?" in url and any(host in url for host in ("google.", "bing.", "duckduckgo.")):
        return False  # a search page's title contains the query: not a landing
    name = site_name(goal)
    if not name:
        return True
    host = host_of(url)
    title = str(getattr(obs, "title", ""))
    return max(name_score(name, host), name_score(name, title)) >= _MIN_MATCH


# ---------------------------------------------------------------- failure hooks

def classify(outcome: str) -> str:
    """Typed failure taxonomy for one tool outcome ("" when it succeeded)."""
    text = (outcome or "").lower()
    if "does not exist" in text or "nxdomain" in text:
        return "dns"
    if "certificate" in text or "not the real" in text:
        return "wrong_site"
    if "stale" in text:
        return "stale_ref"
    if "not_found" in text or "no element" in text:
        return "not_found"
    if "hidden" in text:
        return "hidden"
    if "disabled" in text:
        return "blocked"
    if "timeout" in text:
        return "timeout"
    if "failed" in text or "error" in text:
        return "failed"
    return ""


def correction(kind: str, tried: list[str]) -> str:
    """One-line mechanistic redirect for a failure kind."""
    advice = {
        "dns": "that domain does not exist; do not retry it",
        "wrong_site": "that is not the named site; do not retry it",
        "stale_ref": "the element changed; find it by its text, then click",
        "not_found": "the element is gone; re-read the page or scroll",
        "hidden": "the element is offscreen; scroll it into view, then click",
        "blocked": "the control is disabled; stop and ask the user",
        "timeout": "the page was slow; go back or try once more",
        "failed": "that action failed; pick a different approach",
    }.get(kind, "that action failed; pick a different approach")
    tail = f" (already tried: {', '.join(tried[-3:])})" if tried else ""
    return f"Rejected: {advice}{tail}."


_MENU = [
    ("search_web", "search the web for the goal and click the first organic result"),
    ("find", "find the control by its text on this page, then click it"),
    ("scroll", "scroll to bring the control into view"),
    ("ask_user", "stop and tell the user what is blocking the goal"),
]


def recovery_options(kind: str, tried: list[str]) -> list[str]:
    """Ordered recovery menu minus anything already attempted."""
    preferred = {
        "dns": ["search_web", "ask_user"],
        "wrong_site": ["search_web", "ask_user"],
        "stale_ref": ["find", "scroll", "search_web"],
        "not_found": ["find", "scroll", "search_web"],
        "hidden": ["scroll", "find", "ask_user"],
        "blocked": ["ask_user"],
        "timeout": ["search_web", "find", "ask_user"],
    }.get(kind, ["search_web", "find", "ask_user"])
    tried_norm = {norm(t) for t in tried}
    menu = {name: text for name, text in _MENU}
    ordered = [f"{name}: {menu[name]}" for name in preferred if norm(name) not in tried_norm]
    rest = [f"{name}: {text}" for name, text in _MENU
            if name not in preferred and norm(name) not in tried_norm]
    return ordered + rest


def dead_end(title: str, manifest: str, goal: str) -> str:
    """A reason the goal cannot proceed without the user ("" when it can)."""
    text = f"{title}\n{manifest}"
    if _CAPTCHA_RE.search(text):
        return "captcha"
    if _OUT_OF_STOCK_RE.search(text) and _BUY_GOAL_RE.search(goal):
        return "out_of_stock"
    sign_in = bool(_SIGNIN_TITLE_RE.search(title or "")) or (
        bool(_PASSWORD_RE.search(manifest or "")) and bool(_SIGNIN_BUTTON_RE.search(manifest or ""))
    )
    if sign_in and not _AUTH_GOAL_RE.search(goal):
        return "sign_in"
    return ""


def ask_message(reason: str, query: str = "") -> str:
    return {
        "captcha": "This page wants a captcha solved before it continues.",
        "consent": "The search page is asking to confirm before it searches; finish that once and ask me again.",
        "not_found": f"I Googled \u201c{query}\u201d but couldn't find the site. What is it?",
        "out_of_stock": "That item is out of stock, so I stopped.",
        "sign_in": "This page needs you to sign in before it continues.",
    }.get(reason, "This page needs your help before I can continue.")


def action_sig(action) -> str:
    target = (action.ref or action.key or action.url or action.text or "").strip().strip("[]")
    return f"{action.tool}:{target}"
