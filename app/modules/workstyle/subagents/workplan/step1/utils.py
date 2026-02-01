
from typing import Any, Dict, List, Literal, Optional, Tuple

from pydantic import BaseModel, ConfigDict, Field
from difflib import SequenceMatcher

from app.modules.workstyle.subagents.workplan.contracts import OfficeConfirmExtract, OfficeIntentExtract


def _norm(s: str) -> str:
    return " ".join((s or "").strip().casefold().split())


def _best_similarity_match(
    query: str,
    offices: List[Dict[str, str]],
    *,
    min_score: float = 0.72,
) -> Tuple[Optional[Dict[str, str]], float]:
    """Returns (best_office_dict, score). If score < min_score -> (None, score)."""
    q = _norm(query)
    if not q or not offices:
        return None, 0.0

    best: Optional[Dict[str, str]] = None
    best_score = 0.0
    for o in offices:
        name = _norm(o.get("name", ""))
        if not name:
            continue
        score = SequenceMatcher(None, q, name).ratio()
        if score > best_score:
            best_score = score
            best = o

    if best is None:
        return None, 0.0
    if best_score < min_score:
        return None, best_score
    return best, best_score


def _ensure_office_selected(
    *,
    draft: Dict[str, Any],
    user_text: str,
    offices: List[Dict[str, str]],
    llm_extract,  
    min_similarity_score: float = 0.72,
) -> Dict[str, Any]:
    """
    Step-1 office resolver.

    Inputs:
      - draft: wizard draft dict
      - user_text: latest user message
      - offices: list of {"id": "...", "name": "..."} fetched from API
      - llm_extract: callable like: llm_extract(model_cls, system_prompt, user_prompt) -> model_instance
          (Keep this minimal by adapting to your current LLM service in ONE place.)

    Output:
      - updated draft with one of these outcomes:
        A) exact match:
            draft["office_id"], draft["office_name"] set
            confirmation flags cleared
        B) suggestion needs confirmation:
            draft["office_needs_confirmation"] = True
            draft["office_candidate"] = {"id","name","score"}
            (no office_id yet)
        C) no match:
            draft["office_no_match"] = <the requested office string>
            draft["office_options"] = offices (for UI / user selection)
            (no office_id)
    """
    
    if not offices:
        draft.data["handoff_agent"] = "add_office"
        draft.data["handoff_reason"] = "zero_offices"
        draft.response_text = (
            "No offices exist for this employer yet.\n"
            "Let’s add the first office now."
        )
        return draft
     # Always store latest options for the user (helps when "no match" happens)
    draft["office_options"] = offices
    print(draft)
 
    # -------------------------
    # If we are waiting for confirmation, interpret yes/no via LLM
    # -------------------------
    if draft.get("office_needs_confirmation") is True and draft.get("office_candidate"):
        cand = draft["office_candidate"]
        sys = (
            "You detect whether the user is confirming an office suggestion.\n"
            "Return is_confirm=true if user accepts (yes/okay/sure/confirm), "
            "false if user rejects (no/not this/another), null if unclear."
        )
        usr = f"Suggested office: {cand.get('name')}\nUser message: {user_text}"
        confirm = llm_extract(OfficeConfirmExtract, sys, usr)
        if not isinstance(confirm, OfficeConfirmExtract):
            return draft

        if confirm.is_confirm is True:
            # accept candidate
            draft["office_id"] = cand["id"]
            draft["office_name"] = cand["name"]
            # clear flags
            draft.pop("office_needs_confirmation", None)
            draft.pop("office_candidate", None)
            draft.pop("office_no_match", None)
            return draft

        if confirm.is_confirm is False:
            # reject candidate: clear candidate, keep user in step 1
            draft.pop("office_needs_confirmation", None)
            draft.pop("office_candidate", None)
            # allow user to choose from list (or type again)
            draft["office_no_match"] = (draft.get("office_name") or "").strip() or None
            draft["office_id"] = None
            draft["office_name"] = None
            return draft

        # unclear: keep waiting for confirmation (no deterministic reply here)
        return draft

    # -------------------------
    # Otherwise, extract intended office name from the message via LLM
    # -------------------------
    sys = (
        "You extract an office name from the user's message.\n"
        "Context: The user is currently answering Step 1 (Select office).\n"
        "Rules:\n"
        "- Default behavior: return the user's message text as the office name.\n"
        "- Accept numbers and units too (e.g., '10 hours', '3', '1.5', '09:00'). They are valid office names here.\n"
        "- Return null ONLY if the message is clearly not an answer, e.g. greeting/question, or a control command.\n"
        "- Control commands that must return null: skip, cancel, stop, exit, quit, back, restart, help, yes, no.\n\n"
        "Examples:\n"
        "User: 10 hours -> mentioned_office_name: '10 hours'\n"
        "User: 3 -> mentioned_office_name: '3'\n"
        "User: cairoHQ -> mentioned_office_name: 'cairoHQ'\n"
        "User: hi -> mentioned_office_name: null\n"
        "User: what is a workplan? -> mentioned_office_name: null\n"
        "User: cancel -> mentioned_office_name: null\n"
    )

    office_names = [o.get("name", "") for o in offices if o.get("name")]
    print("OFFICE:", office_names)
    print("user_text: ", user_text)
    usr = (
        # f"Known offices: {office_names}\n\n"
        f"User message: {user_text}\n\n"
        "Return the name which can be used as office name."
        "Return ONLY valid JSON in this shape:\n"
    )
    intent = llm_extract(OfficeIntentExtract, sys, usr)
    print("Intent: ",intent)
    if not isinstance(intent, OfficeIntentExtract):
        return draft
    requested = (intent.mentioned_office_name or "").strip()
    print("Requested: ", requested)
    if not requested:
        # No office provided; keep draft unchanged (wizard will re-ask via its normal prompt)
        return draft

    # -------------------------
    # Try exact match (normalized)
    # -------------------------
    req_norm = _norm(requested)
    print("Norm: ",req_norm)
    for o in offices:
        if _norm(o.get("name", "")) == req_norm:
            print("yes")
            print(draft)
            draft["office_id"] = o["id"]
            draft["office_name"] = o["name"]
            draft.pop("office_needs_confirmation", None)
            draft.pop("office_candidate", None)
            draft.pop("office_no_match", None)
            return draft

    # -------------------------
    # No exact match -> propose best similar (needs confirmation)
    # -------------------------
    best, score = _best_similarity_match(requested, offices, min_score=min_similarity_score)
    if best:
        draft["office_id"] = None
        draft["office_name"] = requested  # keep what user said
        draft["office_needs_confirmation"] = True
        draft["office_candidate"] = {"id": best["id"], "name": best["name"], "score": score}
        draft.pop("office_no_match", None)
        print("best score")
        print(draft)
        return draft

    # -------------------------
    # No similar match -> expose list for explicit choice
    # -------------------------
    draft["office_id"] = None
    draft["office_name"] = None
    draft["office_no_match"] = requested
    draft.pop("office_needs_confirmation", None)
    draft.pop("office_candidate", None)
    return draft