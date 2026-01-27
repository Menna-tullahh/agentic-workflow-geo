from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Iterable, Optional, Tuple


@dataclass(frozen=True)
class Office:
    id: str
    name: str


@dataclass(frozen=True)
class OfficeSuggestion:
    office: Office
    score: float  # 0..1


def _norm(s: str) -> str:
    return " ".join((s or "").strip().casefold().split())


def best_office_match(
    user_input: str,
    offices: Iterable[Office],
    *,
    min_score: float = 0.72,
) -> Tuple[Optional[Office], Optional[OfficeSuggestion]]:
    """
    Returns (exact_match, suggestion):
      - exact_match != None => exact normalized match
      - suggestion != None  => best fuzzy match above min_score
      - both None           => no match
    """
    ui = _norm(user_input)
    if not ui:
        return None, None

    offices_list = list(offices)
    for o in offices_list:
        if _norm(o.name) == ui:
            return o, None

    best_score = 0.0
    best_office: Optional[Office] = None
    for o in offices_list:
        score = SequenceMatcher(None, ui, _norm(o.name)).ratio()
        if score > best_score:
            best_score = score
            best_office = o

    if best_office is None or best_score < min_score:
        return None, None

    return None, OfficeSuggestion(office=best_office, score=best_score)
