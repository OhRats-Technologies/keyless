"""Pure fuzzy + spatial region-relevance scoring of spoken targets.

One scorer serves every keyword rung: browser DOM, desktop accessibility, and
screen OCR all emit the same :class:`Candidate`. Spoken vocabulary tables live
in ``keyless.config.vocabulary`` so scoring logic stays decoupled from strings.
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence

from rapidfuzz import fuzz

from keyless.config.vocabulary import DEFAULT_VOCABULARY, TargetingVocabulary
from keyless.gaze.candidates import Candidate

STOP_WORDS = DEFAULT_VOCABULARY.targeting.stop_words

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

#: Smooth Gaussian region-relevance radius around the gaze/pointer anchor (px).
_REGION_BONUS_MAX = 14.0
_REGION_RADIUS_PX = 260.0
#: Gentle far-field penalty beyond the active region, capped so unique targets
#: elsewhere on screen still match cleanly.
_FAR_START_PX = 320.0
_FAR_PENALTY_PER_PX = 0.015
_MAX_FAR_PENALTY = 12.0


def spatial_relevance(distance_px: float) -> float:
    """Region-relevance adjustment from absolute Euclidean distance to anchor.

    Eye gaze and cursor hover are noisy region signals rather than exact click
    points: nearby controls receive a smooth Gaussian boost (+14 at 0 px,
    ~+11 at 120 px) while distant controls receive a capped penalty (-12 max).
    The ~23-point swing breaks ties between duplicate controls (e.g. multiple
    'three dots' buttons) without overriding a unique exact label elsewhere.
    """
    d = max(0.0, float(distance_px))
    near_bonus = _REGION_BONUS_MAX * math.exp(-((d / _REGION_RADIUS_PX) ** 2))
    far_penalty = min(_MAX_FAR_PENALTY, max(0.0, d - _FAR_START_PX) * _FAR_PENALTY_PER_PX)
    return near_bonus - far_penalty


def collapse_spelled_letters(
    text: str,
    *,
    vocab: TargetingVocabulary = DEFAULT_VOCABULARY.targeting,
) -> str:
    """Collapse spelled-out letter runs like 'H E T Z and E R' -> 'hetzner'."""
    raw_tokens = [t for t in re.split(r"\W+", text.lower()) if t]
    if len(raw_tokens) < 3:
        return text

    letter_map = vocab.spoken_letter_map

    def _is_single(tok: str) -> bool:
        return len(tok) == 1 and tok.isalpha()

    out: list[str] = []
    i = 0
    n = len(raw_tokens)
    while i < n:
        if _is_single(raw_tokens[i]):
            letters = [raw_tokens[i]]
            j = i + 1
            while j < n:
                tok = raw_tokens[j]
                if _is_single(tok):
                    letters.append(tok)
                    j += 1
                elif tok in letter_map and j + 1 < n and _is_single(raw_tokens[j + 1]):
                    letters.append(letter_map[tok])
                    j += 1
                else:
                    break
            if len(letters) >= 3:
                out.append("".join(letters))
                i = j
                continue
        out.append(raw_tokens[i])
        i += 1
    return " ".join(out)


def _phonetic_skeleton(word: str) -> str:
    """Lightweight consonant-skeleton phonetic key for ASR proper-noun repair."""
    w = re.sub(r"[^a-z]", "", word.lower())
    if not w:
        return ""
    w = w.replace("ph", "f").replace("ck", "k").replace("tz", "ts").replace("qu", "kw")
    head = w[0]
    body = re.sub(r"[aeiouyh]", "", w[1:])
    return head + re.sub(r"(.)\1+", r"\1", body)


def clean_query(
    query: str,
    *,
    vocab: TargetingVocabulary = DEFAULT_VOCABULARY.targeting,
) -> str:
    collapsed = collapse_spelled_letters(query, vocab=vocab)
    tokens = [t for t in re.split(r"\W+", collapsed.lower()) if t and t not in vocab.stop_words]
    return " ".join(tokens) if tokens else collapsed.lower().strip()


def similarity(
    query_clean: str,
    raw_label: str,
    *,
    vocab: TargetingVocabulary = DEFAULT_VOCABULARY.targeting,
) -> float:
    """0..100 similarity between a cleaned query and one candidate label."""
    clean_label = clean_query(raw_label, vocab=vocab)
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
        # Per-token fuzzy + phonetic match handles ASR proper-noun misspellings
        # inside long tab titles (e.g. 'hatner' vs '[Hetzner] Ignition | Coolify').
        word_best = 0.0
        if len(q_tokens) == 1 and len(q_tokens[0]) >= 4:
            qt = q_tokens[0]
            q_skel = _phonetic_skeleton(qt)
            for lt in lbl_tokens:
                if len(lt) < 3:
                    continue
                r_tok = fuzz.ratio(qt, lt)
                p_tok = fuzz.ratio(q_skel, _phonetic_skeleton(lt)) if q_skel else 0.0
                blended = 0.55 * r_tok + 0.45 * p_tok
                if r_tok >= 70.0 and p_tok >= 75.0:
                    blended = max(blended, 83.0)
                if blended > word_best:
                    word_best = blended

        # Semantic cue for overflow/3-dots triggers ('three dots' -> 'Open menu for ... actions')
        overflow_sim = 0.0
        if query_clean in vocab.overflow_menu_queries:
            raw_words = set(re.split(r"\W+", raw_label.lower()))
            hits = raw_words & vocab.overflow_menu_label_tokens
            if hits:
                overflow_sim = 78.0 if len(hits) >= 2 else 74.0

        sim = max(exact, token_sim, partial_sim, word_best, overflow_sim)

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
    vocab: TargetingVocabulary = DEFAULT_VOCABULARY.targeting,
) -> list[tuple[float, Candidate]]:
    """Score every candidate for ``query``, combining semantic match and spatial relevance."""
    query_clean = clean_query(query, vocab=vocab)
    if not query_clean:
        return []

    tokens = query_clean.split()
    wants_tab = action == "switch_tab"
    wants_editable = action == "type_into" or any(t in vocab.textbox_words for t in tokens)
    wants_button = not wants_editable and not wants_tab and (
        any(t in vocab.button_words for t in tokens) or query_clean in vocab.overflow_menu_queries
    )

    scored: list[tuple[float, Candidate]] = []
    for candidate in candidates:
        if not candidate.text:
            continue
        score = similarity(query_clean, candidate.text.strip(), vocab=vocab)
        if score <= 0.0:
            continue
        x, y, w, h = candidate.bbox
        if wants_tab:
            is_tab_node = candidate.source in _TREE_SOURCES and (
                candidate.role.lower() in ("page tab", "tab", "radio button") and y < 110
            )
            if is_tab_node:
                score += 10.0
                if candidate.role.lower() == "radio button":
                    score += 4.0
            else:
                score -= 10.0
        else:
            score += _role_prior(candidate, wants_editable, wants_button)
            distance = math.hypot(x + w / 2 - gaze[0], y + h / 2 - gaze[1])
            score += spatial_relevance(distance)
        scored.append((score, candidate))

    scored.sort(key=lambda item: item[0], reverse=True)
    return scored


__all__ = [
    "STOP_WORDS",
    "clean_query",
    "collapse_spelled_letters",
    "keyword_scores",
    "similarity",
    "spatial_relevance",
]
