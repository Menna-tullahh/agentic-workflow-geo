from __future__ import annotations

from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional, Tuple

from app.modules.workstyle.subagents.shift.contracts import GenericConfirmExtract, NamedIntentExtract


def _norm(s: str) -> str:
    return " ".join((s or "").strip().casefold().split())


def _best_similarity_match(
    query: str,
    items: List[Dict[str, str]],
    *,
    min_score: float = 0.72,
) -> Tuple[Optional[Dict[str, str]], float]:
    q = _norm(query)
    if not q or not items:
        return None, 0.0

    best: Optional[Dict[str, str]] = None
    best_score = 0.0
    for it in items:
        name = _norm(it.get("name", ""))
        if not name:
            continue
        score = SequenceMatcher(None, q, name).ratio()
        if score > best_score:
            best_score = score
            best = it

    if best is None:
        return None, 0.0
    if best_score < min_score:
        return None, best_score
    return best, best_score


def _ensure_named_item_selected(
    *,
    draft: Dict[str, Any],
    user_text: str,
    items: List[Dict[str, str]],
    name_key: str,
    id_key: str,
    options_key: str,
    needs_confirmation_key: str,
    candidate_key: str,
    no_match_key: str,
    llm_extract,
    min_similarity_score: float = 0.72,
) -> Dict[str, Any]:
    """
    Workplan-style resolver:
    - exact match => set id+name
    - best similarity => ask confirm (needs_confirmation_key + candidate_key)
    - no match => set no_match_key and keep options
    """
    draft[options_key] = items

    # awaiting confirmation
    if draft.get(needs_confirmation_key) is True and draft.get(candidate_key):
        cand = draft[candidate_key]
        sys = (
            "You detect whether the user is confirming a suggestion.\n"
            "Return is_confirm=true if user accepts (yes/okay/sure/confirm), "
            "false if rejects (no/not this/another), null if unclear."
        )
        usr = f"Suggested: {cand.get('name')}\nUser message: {user_text}"
        confirm = llm_extract(GenericConfirmExtract, sys, usr)
        if isinstance(confirm, GenericConfirmExtract):
            if confirm.is_confirm is True:
                draft[id_key] = cand["id"]
                draft[name_key] = cand["name"]
                draft.pop(needs_confirmation_key, None)
                draft.pop(candidate_key, None)
                draft.pop(no_match_key, None)
                return draft
            if confirm.is_confirm is False:
                draft.pop(needs_confirmation_key, None)
                draft.pop(candidate_key, None)
                draft[id_key] = None
                draft[name_key] = None
                draft[no_match_key] = "rejected_suggestion"
                return draft
        return draft

    # extract intended name from text
    sys = (
        "You extract a name the user is selecting.\n"
        "Rules:\n"
        "- Return the user's intended name as mentioned_name.\n"
        "- Return null ONLY if clearly not an answer.\n"
        "- Control commands to treat as null: skip, cancel, back, restart, help, yes, no.\n"
        "Return ONLY JSON."
    )
    usr = f"User message: {user_text}"
    intent = llm_extract(NamedIntentExtract, sys, usr)
    if not isinstance(intent, NamedIntentExtract):
        return draft

    requested = (intent.mentioned_name or "").strip()
    if not requested:
        return draft

    req_norm = _norm(requested)
    for it in items:
        if _norm(it.get("name", "")) == req_norm:
            draft[id_key] = it["id"]
            draft[name_key] = it["name"]
            draft.pop(needs_confirmation_key, None)
            draft.pop(candidate_key, None)
            draft.pop(no_match_key, None)
            return draft

    best, score = _best_similarity_match(requested, items, min_score=min_similarity_score)
    if best:
        draft[id_key] = None
        draft[name_key] = requested
        draft[needs_confirmation_key] = True
        draft[candidate_key] = {"id": best["id"], "name": best["name"], "score": score}
        draft.pop(no_match_key, None)
        return draft

    draft[id_key] = None
    draft[name_key] = None
    draft[no_match_key] = requested
    draft.pop(needs_confirmation_key, None)
    draft.pop(candidate_key, None)
    return draft
