
from app.memory.wizard import WizardState
from app.modules.workstyle.subagents.workplan.utils import _WEEKDAY_FULL, summarize_draft
from app.modules.workstyle.subagents.workplan.workplan_wizard import _current_break_substep


def wizard_prompt(wizard: WizardState) -> str:
    d = wizard.draft
    step = wizard.step

    if wizard.status == "awaiting_confirmation":
        return (
            "Please review the workplan draft below and reply with 'confirm' to create it, or 'no' to cancel.\n\n"
            + summarize_draft(d)
        )

    if step == 1:
        # If we proposed a best match and need the user to confirm
        if d.get("office_needs_confirmation") is True and d.get("office_candidate"):
            cand = d["office_candidate"]
            suggested_name = cand.get("name", "(unknown)")
            return (
                "Step 1/8 — Select office\n"
                "No offices were found with this exact name.\n"
                "Here is the best match I found:\n\n"
                f"- Suggested office: {suggested_name}\n\n"
                "Reply 'confirm' to use this office, or type another office name."
            )

        # If there is no match at all (front-end already shows office options)
        if d.get("office_no_match"):
            return (
                "Step 1/8 — Select office\n"
                "No matching office was found.\n"
                "Please choose one of the available offices shown in the list, "
                "or type another office name."
            )

        # Default prompt
        return (
            "Step 1/8 — Select office\n"
            "Provide the office name.\n"
            "Example: Cairo HQ"
        )

    if step == 2:
        return (
            "Step 2/8 — Workplan name\n"
            "Provide the workplan name.\n"
            "Example: Engineering Standard Plan"
        )

    if step == 3:
        return (
            "Step 3/8 — Working days\n"
            "Provide the working days (at least one weekday).\n"
            "The week start day will be derived from your input (the first day you mention),\n"
            "unless you explicitly write: week start: <weekday>\n\n"
            "Examples:\n"
            "- Sat Sun Mon Tue Wed\n"
            "- Week start: Saturday; Working days: Sat Sun Mon Tue Wed"
        )

    if step == 4:
        work_days = d.get("work_days") or []
        days_txt = ", ".join(_WEEKDAY_FULL.get(x, x) for x in work_days) if work_days else "(no working days set yet)"
        return (
            "Step 4/8 — Remote days\n"
            "Which of the working days are REMOTE? All other working days will be OFFICE.\n\n"
            f"Working days: {days_txt}\n\n"
            "Reply with one of:\n"
            "- 'no remote' (all office)\n"
            "- 'all remote'\n"
            "- list remote days\n"
            "Important: You must not include days outside the working days."
        )

    if step == 5:
        return (
            "Step 5/8 — Attendance buffers\n"
            "Provide any of the following (or explicitly say 'no buffers'):\n"
            "- Clock-in buffer (late minutes)\n"
            "- Early clock-in buffer (minutes)\n"
            "- Auto clock-out time (HH:MM)\n\n"
            "Examples:\n"
            "- Clock in buffer: 10\n"
            "- Early clock in buffer: 15\n"
            "- Auto clock out: 18:00\n"
            "- No buffers"
        )

    if step == 6:
        bs = d.get("break_settings") or {}
        if bs.get("answered") is True or bs.get("skipped") is True:
            # In practice advance_until_blocked should not leave us here, but keep safe.
            return "Step 6/8 — Break settings completed."

        sub = _current_break_substep(d)
        if sub == 1:
            return (
                "Step 6/8 — Break settings (optional)\n"
                "Enter break duration (e.g. '30 minutes' or '1 hour'), or type 'skip' for no breaks."
            )
        if sub == 2:
            return (
                "Step 6/8 — Break settings\n"
                "You entered a break duration. Now enter the break type: 'paid' or 'unpaid'."
            )
        # sub == 3
        return (
            "Step 6/8 — Break settings\n"
            "Optional: enter break start time (e.g. '13:00' or '1pm'), or type 'skip' to continue without a start time."
        )

    if step == 7:
        return (
            "Step 7/8 — Default workplan\n"
            "Set this as the default workplan for new employees?\n"
            "Reply 'yes' or 'no'."
        )

    return (
        "Step 8/8 — Periodic attendance\n"
        "Enable periodic attendance?\n"
        "If enabled, employees receive 3 random notifications and must reply to confirm they are working.\n"
        "Reply 'yes' or 'no'."
    )
