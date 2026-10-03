"""Name matching for sites, employees and tasks: Arabic-aware normalization, a score ladder, and `pick`."""
from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Literal, Sequence

from app.modules.tasks_analyzer.models.resolved import EntityRef

_DIACRITICS = re.compile("[ً-ٰٟ]")
_TATWEEL = "ـ"
_LETTERS = str.maketrans({"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي"})
_PUNCTUATION = re.compile(r"[^\w\s]|_")
SUGGESTION_MIN_SCORE = 0.5
MAX_SUGGESTIONS = 3


def normalize_name(s: str) -> str:
    """casefold; remove Arabic diacritics (U+064B–U+065F, U+0670) and tatweel (U+0640);
    أ إ آ ٱ → ا ; ى → ي ; ة → ه ; ؤ → و ; ئ → ي ; punctuation → space; collapse spaces; strip."""
    text = (s or "").casefold()
    text = _DIACRITICS.sub("", text).replace(_TATWEEL, "")
    text = text.translate(_LETTERS)
    return " ".join(_PUNCTUATION.sub(" ", text).split())


def name_tokens(s: str) -> list[str]:
    return normalize_name(s).split()


@dataclass(frozen=True)
class Candidate:
    ref: EntityRef
    score: float
    reason: Literal["exact", "prefix", "tokens", "token_prefix", "fuzzy"]


def rank(query: str, items: Sequence[EntityRef]) -> list[Candidate]:
    """Score each item (highest first, stable):
       exact normalized equality                                  → 1.00 "exact"
       query tokens are a leading prefix of the name tokens       → 0.95 "prefix"   ("lara" → "Lara Mohamed")
       every query token is a whole token of the name             → 0.90 "tokens"   ("mohamed" → "Lara Mohamed")
       every query token is a prefix of some name token           → 0.85 "token_prefix"
       otherwise difflib.SequenceMatcher(None, q, name).ratio()   → "fuzzy"   (same algorithm as shift/matching.py)"""
    q = normalize_name(query)
    q_tokens = q.split()
    candidates: list[Candidate] = []
    for ref in items:
        name = normalize_name(ref.name)
        n_tokens = name.split()
        if not q:
            candidates.append(Candidate(ref, 0.0, "fuzzy"))
        elif q == name:
            candidates.append(Candidate(ref, 1.0, "exact"))
        elif n_tokens[:len(q_tokens)] == q_tokens:
            candidates.append(Candidate(ref, 0.95, "prefix"))
        elif all(token in n_tokens for token in q_tokens):
            candidates.append(Candidate(ref, 0.90, "tokens"))
        elif all(any(n.startswith(token) for n in n_tokens) for token in q_tokens):
            candidates.append(Candidate(ref, 0.85, "token_prefix"))
        else:
            candidates.append(Candidate(ref, SequenceMatcher(None, q, name).ratio(), "fuzzy"))
    return sorted(candidates, key=lambda c: -c.score)  # sorted() is stable: ties keep the input order


@dataclass(frozen=True)
class MatchResult:
    status: Literal["match", "duplicates", "ambiguous", "none"]
    chosen: list[EntityRef]           # match → 1; duplicates → all refs with the same normalized name
    options: list[EntityRef]          # ambiguous → choices; none → suggestions (score ≥ 0.5, max 3)


def _collapse_by_id(ranked: list[Candidate]) -> list[Candidate]:
    """One candidate per id (an employee can appear under two names): the best-scoring name, first on ties."""
    seen: set[str] = set()
    out = []
    for candidate in ranked:
        if candidate.ref.id not in seen:
            seen.add(candidate.ref.id)
            out.append(candidate)
    return out


def pick(query: str, items: Sequence[EntityRef], *, min_score: float, margin: float = 0.05,
         max_options: int = 5) -> MatchResult:
    """1. ≥ 2 exact matches → 'duplicates' (all of them).
       2. exactly 1 exact → 'match'.
       3. candidates with score ≥ min_score: none → 'none' (with suggestions);
          if the top two are within `margin` (≤) → 'ambiguous' (everything within margin of the top, max 5).
          If all of those share one normalized name → 'duplicates' instead;
          otherwise → 'match' (top).
       Items with the same id are collapsed (an employee can appear under two names)."""
    ranked = _collapse_by_id(rank(query, items))
    exact = [c for c in ranked if c.reason == "exact"]
    if len(exact) >= 2:
        return MatchResult("duplicates", [c.ref for c in exact], [])
    if len(exact) == 1:
        return MatchResult("match", [exact[0].ref], [])

    good = [c for c in ranked if c.score >= min_score]
    if not good:
        suggestions = [c.ref for c in ranked if c.score >= SUGGESTION_MIN_SCORE][:MAX_SUGGESTIONS]
        return MatchResult("none", [], suggestions)

    top = good[0].score
    near = [c for c in good if round(top - c.score, 6) <= margin]  # rounding: 0.90 vs 0.95 is exactly the margin
    if len(near) == 1:
        return MatchResult("match", [near[0].ref], [])
    if len({normalize_name(c.ref.name) for c in near}) == 1:
        return MatchResult("duplicates", [c.ref for c in near], [])
    return MatchResult("ambiguous", [], [c.ref for c in near][:max_options])
