from __future__ import annotations

import difflib
from typing import Any, Dict

from app.memory.manager import is_affirmative


# Words that clearly signal cancel intent, checked with fuzzy matching
_CANCEL_WORDS = {"cancel", "terminate", "abort", "quit", "stop"}

# Multi-word phrases checked as substrings
_CANCEL_PHRASES = {"never mind", "nevermind", "forget it", "i changed my mind", "discard"}

# Words that mean "no, don't cancel" — used when cancel_pending=True
_CANCEL_NO_WORDS = {
    "no", "n", "nope", "back", "go back", "return",
    "continue", "keep going", "don't cancel", "do not cancel",
}


def is_cancel_intent(text: str) -> bool:
    """Return True if the user's text signals a cancel intent.

    Handles exact matches, synonyms (terminate, abort, quit, stop),
    phrase matches (never mind, forget it), and slight typos (cancl, cancle).
    """
    t = (text or "").strip().lower()
    if not t:
        return False

    for phrase in _CANCEL_PHRASES:
        if phrase in t:
            return True

    words = t.split()
    for word in words:
        clean = word.strip(".,!?;:")
        if not clean:
            continue
        if clean in _CANCEL_WORDS:
            return True
        # Fuzzy match for words long enough to avoid false positives
        if len(clean) >= 4:
            matches = difflib.get_close_matches(clean, _CANCEL_WORDS, n=1, cutoff=0.8)
            if matches:
                return True

    return False


def is_cancel_confirmed(text: str) -> bool:
    """Return True if the user said yes to "cancel this setup?".

    "confirm" / "confirmed" don't count: they are how a setup's own review is confirmed,
    and a cancel left pending must never turn a confirmation into a deletion.
    """
    t = (text or "").strip().lower()
    return is_affirmative(t) and t not in {"confirm", "confirmed"}


def is_cancel_declined(text: str) -> bool:
    """Return True if the user explicitly declined the cancel confirmation."""
    t = (text or "").strip().lower()
    return t in _CANCEL_NO_WORDS


def has_active_wizard(state_memory: Dict[str, Any]) -> bool:
    """Return True if any wizard session is currently active."""
    sm = state_memory or {}

    wiz = sm.get("wizard") or {}
    if wiz.get("status") in {"in_progress", "awaiting_confirmation"}:
        return True

    standalone = (sm.get("standalone_agent") or {})
    if standalone.get("active") in ("add_office", "add_team"):
        return True

    workstyle_mem = sm.get("workstyle") or {}
    if workstyle_mem.get("pending_confirmation"):
        return True

    return False


def clear_all_wizard_state(state_memory: Dict[str, Any]) -> Dict[str, Any]:
    """Wipe every wizard-related key from state_memory, leaving other state intact."""
    cleaned = dict(state_memory or {})

    for key in (
        "wizard",
        "standalone_agent",
        "add_office_wizard",
        "add_office_state",
        "add_team_wizard",
        "add_team_state",
        "cancel_pending",
        "cancel_resumed",
    ):
        cleaned.pop(key, None)

    workstyle = dict(cleaned.get("workstyle") or {})
    for key in (
        "pending_confirmation",
        "confirmation",
        "chosen_type",
        "decision",
        "proposed_type",
        "just_confirmed",
        "cancel_resumed",
    ):
        workstyle.pop(key, None)

    if workstyle:
        cleaned["workstyle"] = workstyle
    else:
        cleaned.pop("workstyle", None)

    return cleaned
