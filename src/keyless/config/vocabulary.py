"""Typesafe, immutable vocabulary registry separated from parsing and scoring logic.

Lives in tier 0 (``keyless.config``) so ``platform``, ``targeting``, and
``routing`` share a single source of truth without upward imports or duplicated
string tables. All collections are frozen (``frozenset``, ``tuple``,
``MappingProxyType``) so accidental mutation is impossible and custom/localized
registries can be constructed cleanly for tests or user overrides.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True)
class FillerVocabulary:
    """Hesitations, wrappers, and self-correction cues stripped before command parsing."""

    hesitations: tuple[str, ...]
    leading_wrappers: tuple[str, ...]
    trailing_politeness: tuple[str, ...]
    self_correction_pivots: tuple[str, ...]
    false_start_prefixes: tuple[str, ...]
    restart_command_starters: tuple[str, ...]


@dataclass(frozen=True)
class TargetingVocabulary:
    """Words and semantic cues used to score spoken targets against UI nodes."""

    stop_words: frozenset[str]
    textbox_words: frozenset[str]
    button_words: frozenset[str]
    spoken_letter_map: Mapping[str, str]
    overflow_menu_queries: frozenset[str]
    overflow_menu_label_tokens: frozenset[str]


@dataclass(frozen=True)
class ScreenVocabularyConfig:
    """Stoplist and common-word guardrails for Hex-style on-screen ASR repair."""

    stoplist: frozenset[str]
    common_words: frozenset[str]


@dataclass(frozen=True)
class CommandVocabulary:
    """Deterministic command tables: web shortcuts, app aliases, scroll/UI phrases."""

    web_shortcuts: Mapping[str, str]
    app_aliases: Mapping[str, str]
    known_apps_and_sites: frozenset[str]
    valid_tlds: frozenset[str]
    scroll_top_phrases: frozenset[str]
    scroll_bottom_phrases: frozenset[str]
    ui_action_verbs: tuple[str, ...]
    ui_action_nouns: tuple[str, ...]


@dataclass(frozen=True)
class VocabularyRegistry:
    """Root typed vocabulary bundle shared across targeting and routing."""

    filler: FillerVocabulary
    targeting: TargetingVocabulary
    screen: ScreenVocabularyConfig
    commands: CommandVocabulary


_WEB_SHORTCUTS: Mapping[str, str] = MappingProxyType(
    {
        "youtube": "https://www.youtube.com",
        "youtube music": "https://music.youtube.com",
        "gmail": "https://mail.google.com",
        "mail": "https://mail.google.com",
        "google": "https://www.google.com",
        "github": "https://github.com",
        "reddit": "https://www.reddit.com",
        "x": "https://x.com",
        "twitter": "https://x.com",
        "gemini": "https://gemini.google.com",
        "chatgpt": "https://chatgpt.com",
        "claude": "https://claude.ai",
        "notion": "https://www.notion.so",
        "figma": "https://www.figma.com",
        "linear": "https://linear.app",
        "netflix": "https://www.netflix.com",
        "wikipedia": "https://en.wikipedia.org",
        "hacker news": "https://news.ycombinator.com",
        "amazon": "https://www.amazon.com",
        "linkedin": "https://www.linkedin.com",
        "twitch": "https://www.twitch.tv",
        "google calendar": "https://calendar.google.com",
        "google docs": "https://docs.google.com",
        "google drive": "https://drive.google.com",
        "google maps": "https://maps.google.com",
    }
)

_APP_ALIASES: Mapping[str, str] = MappingProxyType(
    {
        "vscode": "visual studio code",
        "vs code": "visual studio code",
        "code": "visual studio code",
        "chrome": "google chrome",
        "claw": "claude",
    }
)

_NATIVE_APPS: frozenset[str] = frozenset(
    {
        "chrome", "google chrome", "safari", "firefox", "arc", "brave",
        "terminal", "iterm", "finder", "slack", "discord", "spotify", "notes",
        "messages", "calendar", "vscode", "vs code", "visual studio code",
        "cursor", "xcode", "system settings", "activity monitor", "preview",
        "whatsapp", "telegram", "obsidian", "outlook", "cluely", "hex",
    }
)

DEFAULT_VOCABULARY = VocabularyRegistry(
    filler=FillerVocabulary(
        hesitations=("umm", "uhh", "erm", "um", "uh", "er", "ah"),
        leading_wrappers=(
            "hey", "hi", "hello", "okay", "ok", "alright", "all right",
            "so", "well", "now", "right", "like", "just", "actually", "wait", "please",
            "can you", "could you", "would you", "will you",
            "go ahead and", "try to",
        ),
        trailing_politeness=("please", "thanks", "thank you", "for me", "right now"),
        self_correction_pivots=("i mean", "never mind", "nevermind", "sorry", "no", "wait", "actually"),
        false_start_prefixes=("click on", "click at", "click the", "click", "hover over", "hover on", "hover", "press", "tap", "select"),
        restart_command_starters=(
            "open ", "launch ", "go to ", "switch to ", "close ", "scroll ",
            "search ", "type ", "dictate ", "new tab", "next tab", "previous tab",
            "refresh", "reload", "undo", "redo", "copy", "paste", "go back", "go forward",
        ),
    ),
    targeting=TargetingVocabulary(
        stop_words=frozenset(
            {
                "on", "the", "a", "an", "to", "in", "into", "at", "for", "of", "my",
                "this", "that", "button", "link", "icon", "box", "field", "tab", "area",
                "says", "say", "reading", "reads", "labeled", "labelled", "called",
                "named", "with", "text", "where", "it", "place",
            }
        ),
        textbox_words=frozenset(
            {
                "box", "textbox", "input", "field", "prompt", "question", "chat",
                "write", "message", "search", "bar",
            }
        ),
        button_words=frozenset(
            {
                "button", "submit", "send", "icon", "run", "play", "stop", "copy",
                "close", "menu", "gear", "mic", "microphone", "dots",
            }
        ),
        spoken_letter_map=MappingProxyType(
            {
                "and": "n", "an": "n", "en": "n", "are": "r",
                "be": "b", "bee": "b", "see": "c", "sea": "c",
                "dee": "d", "ef": "f", "gee": "g", "jay": "j",
                "kay": "k", "el": "l", "em": "m", "oh": "o",
                "pee": "p", "cue": "q", "queue": "q", "es": "s",
                "tee": "t", "you": "u", "vee": "v", "ex": "x",
                "why": "y", "zee": "z", "zed": "z",
            }
        ),
        overflow_menu_queries=frozenset(
            {
                "three dots", "3 dots", "dots", "three dot", "3 dot",
                "more options", "more actions", "more menu", "overflow",
                "ellipsis", "kebab", "kebab menu", "options menu", "action menu",
            }
        ),
        overflow_menu_label_tokens=frozenset(
            {"menu", "more", "options", "actions", "ellipsis", "dots", "overflow"}
        ),
    ),
    screen=ScreenVocabularyConfig(
        stoplist=frozenset(
            {
                "recent", "sidebar", "settings", "search", "home", "file", "edit", "view",
                "window", "help", "new", "open", "save", "close", "share", "more", "today",
                "back", "forward", "reload", "refresh", "tab", "tabs", "group", "part",
                "chrome", "google", "safari", "firefox", "button", "menu", "panel", "page",
                "link", "input", "field", "history", "bookmarks", "profiles", "downloads",
                "info", "debug", "error", "warn", "todo", "fixme", "note", "trace",
                "high", "memory", "usage", "address", "desktop", "application",
            }
        ),
        common_words=frozenset(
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
        ),
    ),
    commands=CommandVocabulary(
        web_shortcuts=_WEB_SHORTCUTS,
        app_aliases=_APP_ALIASES,
        known_apps_and_sites=frozenset(_WEB_SHORTCUTS.keys()) | _NATIVE_APPS,
        valid_tlds=frozenset(
            {
                "com", "org", "net", "io", "ai", "dev", "app", "co", "gg", "tv", "me",
                "edu", "gov", "ca", "uk", "de", "fr", "jp", "xyz", "sh", "so", "cloud",
                "tech", "news", "info", "page", "site", "online", "store", "live", "fm",
                "to", "ly", "ch", "nl", "eu",
            }
        ),
        scroll_top_phrases=frozenset(
            {
                "scroll to top", "scroll to the top", "scroll to the top of the page",
                "scroll all the way up", "all the way up", "go all the way up",
                "scroll to the very top", "scroll top", "go to top", "go to the top",
                "go to the top of the page", "top of page", "top of the page",
            }
        ),
        scroll_bottom_phrases=frozenset(
            {
                "scroll to bottom", "scroll to the bottom", "scroll to the bottom of the page",
                "scroll all the way down", "all the way down", "go all the way down",
                "scroll to the very bottom", "scroll bottom", "go to bottom", "go to the bottom",
                "go to the bottom of the page", "bottom of page", "bottom of the page",
            }
        ),
        ui_action_verbs=("close", "hide", "show", "toggle", "collapse", "expand", "open"),
        ui_action_nouns=(
            "sidebar", "side bar", "menu", "panel", "drawer", "settings",
            "notifications", "profile", "inspector", "console",
            "search bar", "search box", "filter", "filters", "detail", "details",
        ),
    ),
)

__all__ = [
    "CommandVocabulary",
    "DEFAULT_VOCABULARY",
    "FillerVocabulary",
    "ScreenVocabularyConfig",
    "TargetingVocabulary",
    "VocabularyRegistry",
]
