from typing import Any, Dict, List, Optional, Tuple
import re


import re
from typing import Any, Dict, Optional, Tuple, Type

from pydantic import BaseModel, Field


class WorkplanEditIntentExtract(BaseModel):
    wants_edit: bool = Field(
        description="True if the user wants to edit/modify a previously filled step/field in the workplan wizard."
    )
    target_step: Optional[int] = Field(
        default=None,
        description="Wizard step number to edit. Must be an integer 1..8 if wants_edit is true and target is known."
    )
    new_value: Optional[str] = Field(
        default=None,
        description="If the user provided the replacement value in the same message, put it here; otherwise null."
    )
    confidence: float = Field(default=0.0, description="0..1 confidence.")
    needs_clarification: bool = Field(
        default=False,
        description="True if user wants to edit but it is ambiguous which step/field to edit."
    )


def _llm_parse_edit_request(
    *,
    llm_extract: Any,   # same callable you already pass around (model_cls, sys, usr) -> obj|None
    user_text: str,
    current_step: int,
) -> Optional[Tuple[int, str]]:
    """
    Returns (target_step, remainder_text_to_apply_now) or None if not an edit request.
    Uses LLM structured extraction (no keyword tables).
    """
    sys = (
        "You detect whether the user wants to edit a previously filled part of a workplan wizard.\n"
        "The wizard has steps 1..8:\n"
        "1) Select office\n"
        "2) Workplan name\n"
        "3) Week start day + working days\n"
        "4) Day modes (remote/onsite by day)\n"
        "5) Attendance buffers (clock-in/early/auto clock-out)\n"
        "6) Break settings\n"
        "7) Default workplan flag\n"
        "8) Periodic attendance settings\n\n"
        "Rules:\n"
        "- Set wants_edit=true only if the user is asking to change/modify something already set.\n"
        "- If they specify a step number, use it.\n"
        "- If they mention a field (like office / workplan name / break / buffers / week start / days / remote/onsite), map it to the correct step.\n"
        "- If the message includes the new value (e.g. 'edit office to Cairo HQ'), put it in new_value.\n"
        "- If they want to edit but the target step is ambiguous, set needs_clarification=true and leave target_step=null.\n"
    )
    usr = (
        f"Current wizard step: {current_step}\n"
        f"User message: {user_text}\n\n"
        "Return JSON for WorkplanEditIntentExtract only."
    )

    intent = llm_extract(WorkplanEditIntentExtract, sys, usr)
    if not isinstance(intent, WorkplanEditIntentExtract):
        return None

    if not intent.wants_edit:
        return None

    # If ambiguous, you can choose to just re-ask; but per your preference, we do best-effort:
    # If target_step missing, fall back to current_step (edit what we're on).
    step = intent.target_step if isinstance(intent.target_step, int) else current_step
    if step < 1 or step > 8:
        step = current_step

    remainder = (intent.new_value or "").strip()
    return step, remainder



def _clear_step_fields(draft: Dict[str, Any], step: int) -> None:
    """
    Remove the fields that "belong" to a step so the wizard becomes blocked at that step.
    We only clear that step (not later steps), so after re-answering it,
    the wizard can advance quickly through already-filled later data.
    """
    if step == 1:
        for k in (
            "office_id", "office_name",
            # office matching/transient keys (your project uses these)
            "office_candidate", "office_needs_confirmation", "office_no_match", "office_original_input",
            "office_options",
        ):
            draft.pop(k, None)

    elif step == 2:
        draft.pop("workplan_name", None)

    elif step == 3:
        draft.pop("work_days", None)
        draft.pop("week_start_day", None)

    elif step == 4:
        # day_modes is nested
        dm = draft.get("day_modes")
        if isinstance(dm, dict):
            dm.pop("answered", None)
            dm.pop("modes", None)
            if not dm:
                draft.pop("day_modes", None)
        else:
            draft.pop("day_modes", None)

    elif step == 5:
        ab = draft.get("attendance_buffers")
        if isinstance(ab, dict):
            ab.pop("answered", None)
            # keep other keys? safest to clear full object so step is re-asked cleanly
            draft.pop("attendance_buffers", None)
        else:
            draft.pop("attendance_buffers", None)

    elif step == 6:
        bs = draft.get("break_settings")
        if isinstance(bs, dict):
            bs.pop("answered", None)
            bs.pop("skipped", None)
            bs.pop("break_type", None)
            bs.pop("break_duration", None)
            bs.pop("break_time", None)
            if not bs:
                draft.pop("break_settings", None)
        else:
            draft.pop("break_settings", None)

    elif step == 7:
        draft.pop("is_default", None)

    elif step == 8:
        draft.pop("periodic_attendance", None)
