from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Iterable, Optional, Tuple, TypeVar, Protocol


class HasName(Protocol):
    id: str
    name: str


T = TypeVar("T", bound=HasName)


@dataclass(frozen=True)
class NameSuggestion:
    item: HasName
    score: float  # 0..1


def _norm(s: str) -> str:
    return " ".join((s or "").strip().casefold().split())


def best_name_match(
    user_input: str,
    items: Iterable[T],
    *,
    min_score: float = 0.72,
) -> Tuple[Optional[T], Optional[NameSuggestion]]:
    """Return (exact_match, suggestion) by comparing against `item.name`."""
    ui = _norm(user_input)
    if not ui:
        return None, None

    items_list = list(items)

    for it in items_list:
        if _norm(it.name) == ui:
            return it, None

    best_score = 0.0
    best_item: Optional[T] = None
    for it in items_list:
        score = SequenceMatcher(None, ui, _norm(it.name)).ratio()
        if score > best_score:
            best_score = score
            best_item = it

    if best_item is None or best_score < min_score:
        return None, None

    return None, NameSuggestion(item=best_item, score=best_score)
