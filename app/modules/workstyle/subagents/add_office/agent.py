from __future__ import annotations

import re
from typing import Any, Dict, List, Optional, Tuple


_DONE_WORDS = {"done", "finish", "finished", "complete", "completed", "confirm", "created", "ok"}


def _extract_done(text: str) -> bool:
    t = (text or "").strip().lower()
    if not t:
        return False
    # If user explicitly says any completion word, treat as done
    if any(w in t.split() for w in _DONE_WORDS):
        return True
    # Also handle "yes" style confirmations
    if t in {"yes", "y", "sure"}:
        return True
    return False


def _extract_office_name(text: str) -> Optional[str]:
    """
    Lightweight heuristic: if user writes "office: Cairo HQ" or "Cairo HQ", capture a short label.
    This is ONLY to allow reroute testing; replace with real create-office later.
    """
    t = (text or "").strip()
    if not t:
        return None

    # Prefer explicit labeling
    m = re.search(r"\boffice\s*[:\-]\s*(.+)$", t, flags=re.IGNORECASE)
    if m:
        name = m.group(1).strip()
        return name[:80] if name else None

    # Otherwise, if text is short-ish and not a question, treat as a name
    if "?" not in t and 1 <= len(t) <= 80:
        # avoid pure "done/confirm" as name
        if t.lower() not in _DONE_WORDS:
            return t

    return None


def _slugify_id(name: str) -> str:
    s = re.sub(r"[^a-zA-Z0-9]+", "_", name).strip("_")
    return s[:32] or "office"


def handle_add_office_agent(
    *,
    memory: Dict[str, Any],
    user_text: str,
) -> Tuple[Dict[str, Any], str, List[str], bool, Optional[Dict[str, Any]]]:
    """
    One-step placeholder:
      - Extracts 'done' from the user message.
      - If done=True, also tries to extract an office name to hand back to workplan wizard
        (so you can reroute without looping).
    """
    done = _extract_done(user_text)

    if not done:
        return (
            memory,
            (
                "Add Office (placeholder)\n"
                "When you finish adding the office externally, reply **done** (or **confirm**).\n"
                "Optional: include the office name, e.g. `done office: Cairo HQ`."
            ),
            [],
            False,
            None,
        )

    name = _extract_office_name(user_text) or "New Office"
    created = {"id": _slugify_id(name), "name": name}

    return (
        memory,
        f"Add Office marked as done. Returning to Workplan wizard with office **{name}**.",
        [],
        True,
        created,
    )
