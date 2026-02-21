from __future__ import annotations

from typing import Any, Dict, Optional, Tuple
from pydantic import BaseModel, Field


class ShiftEditIntentExtract(BaseModel):
    wants_edit: bool = Field(default=False)
    target_step: Optional[int] = Field(default=None)
    new_value: Optional[str] = Field(default=None)
    confidence: float = Field(default=0.0)
    needs_clarification: bool = Field(default=False)


def _llm_parse_edit_request(
    *,
    llm_extract: Any,  # callable(model_cls, sys, usr)->obj
    user_text: str,
    current_step: int,
) -> Optional[Tuple[int, str]]:
    sys = (
        "You detect whether the user wants to edit a previously filled part of a shift wizard.\n"
        "The wizard has steps 1..10:\n"
        "1) Shift name\n"
        "2) Recurrence type (one time / weekly / monthly)\n"
        "3) Dates (one date OR start+end)\n"
        "4) Start time + end time\n"
        "5) Office\n"
        "6) Team\n"
        "7) Employees\n"
        "8) Break type (optional)\n"
        "9) Break duration (optional)\n"
        "10) Confirm\n\n"
        "Rules:\n"
        "- wants_edit=true only if user is asking to change something already set.\n"
        "- If they mention a field, map it to the correct step.\n"
        "- If they provide replacement value in the same message, put it in new_value.\n"
        "- If ambiguous, needs_clarification=true and target_step=null.\n"
        "Return JSON for ShiftEditIntentExtract only."
    )
    usr = f"Current wizard step: {current_step}\nUser message: {user_text}"
    intent = llm_extract(ShiftEditIntentExtract, sys, usr)
    if not isinstance(intent, ShiftEditIntentExtract):
        return None
    if not intent.wants_edit:
        return None

    step = intent.target_step if isinstance(intent.target_step, int) else current_step
    if step < 1 or step > 10:
        step = current_step

    remainder = (intent.new_value or "").strip()
    return step, remainder


def _clear_step_fields(draft: Dict[str, Any], step: int) -> None:
    if step == 1:
        draft.pop("shift_name", None)

    elif step == 2:
        # Step 2 affects step 3 (dates) and beyond.
        for k in ("recurring_choice", "recurring", "recurring_style"):
            draft.pop(k, None)

        # IMPORTANT: clear step 3 because it depends on step 2.
        draft.pop("start_date", None)
        draft.pop("end_date", None)

    elif step == 3:
        draft.pop("start_date", None)
        draft.pop("end_date", None)

    elif step == 4:
        draft.pop("start_time", None)
        draft.pop("end_time", None)

    elif step == 5:
        for k in (
            "office_id", "office_name",
            "office_candidate", "office_needs_confirmation", "office_no_match",
            "office_options",
        ):
            draft.pop(k, None)

    elif step == 6:
        for k in (
            "team_id", "team_name",
            "team_candidate", "team_needs_confirmation", "team_no_match",
            "team_options",
        ):
            draft.pop(k, None)

    elif step == 7:
        for k in ("employees", "employee_options", "employees_no_match"):
            draft.pop(k, None)

    elif step == 8:
        b = draft.get("break")
        if isinstance(b, dict):
            b.pop("answered", None)
            b.pop("skipped", None)
            b.pop("break_type", None)
            if not b:
                draft.pop("break", None)
        else:
            draft.pop("break", None)

    elif step == 9:
        b = draft.get("break")
        if isinstance(b, dict):
            b.pop("duration_minutes", None)

    elif step == 10:
        draft.pop("confirm", None)
