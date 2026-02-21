from __future__ import annotations

from app.memory.wizard import WizardState
from app.modules.workstyle.subagents.shift.utils import summarize_draft


def wizard_prompt(wizard: WizardState) -> str:
    d = wizard.draft
    step = wizard.step

    if wizard.status == "awaiting_confirmation":
        return (
            "Step 10/10 — Confirm shift\n"
            "Please review the shift draft below.\n\n"
            "Reply with:\n"
            "- 'confirm publish' to publish\n"
            "- 'confirm draft' to save as draft\n"
            + summarize_draft(d)
        )

    if step == 1:
        return (
            "Step 1/10 — Shift name\n"
            "Provide the shift name.\n"
            "Example: Morning Shift"
        )

    if step == 2:
        return (
            "Step 2/10 — Recurrence type\n"
            "Choose one:\n"
            "- one time\n"
            "- recurring weekly\n"
            "- recurring monthly"
        )

    if step == 3:
        if d.get("recurring_choice") == "one_time":
            return (
                "Step 3/10 — Date\n"
                "Provide the shift date (YYYY-MM-DD)."
            )
        return (
            "Step 3/10 — Start and end dates\n"
            "Provide start date and end date (YYYY-MM-DD).\n"
            "Example: start 2026-03-01 end 2026-03-31"
        )

    if step == 4:
        return (
            "Step 4/10 — Start and end time\n"
            "Provide start time and end time (HH:MM 24h).\n"
            "Example: 09:00 to 17:00"
        )

    if step == 5:
        if d.get("office_needs_confirmation") is True and d.get("office_candidate"):
            cand = d["office_candidate"]
            return (
                "Step 5/10 — Select office\n"
                "No offices were found with this exact name.\n"
                "Here is the best match I found:\n\n"
                f"- Suggested office: {cand.get('name', '(unknown)')}\n\n"
                "Reply 'confirm' to use this office, or type another office name."
            )

        if d.get("office_no_match"):
            return (
                "Step 5/10 — Select office\n"
                "No matching office was found.\n"
                "Please choose one of the available offices shown in the list, "
                "or type another office name."
            )

        return (
            "Step 5/10 — Select office\n"
            "Provide the office name.\n"
            "Example: Cairo HQ"
        )

    if step == 6:
        if d.get("team_needs_confirmation") is True and d.get("team_candidate"):
            cand = d["team_candidate"]
            return (
                "Step 6/10 — Select team\n"
                "No teams were found with this exact name.\n"
                "Best match:\n\n"
                f"- Suggested team: {cand.get('name', '(unknown)')}\n\n"
                "Reply 'confirm' to use this team, or type another team name."
            )

        if d.get("team_no_match"):
            return (
                "Step 6/10 — Select team\n"
                "No matching team was found.\n"
                "Please choose one of the teams shown in the list, or type another team name."
            )

        return (
            "Step 6/10 — Select team\n"
            "Type the team name.\n"
            "Example: human resources"
        )

    if step == 7:
        if d.get("employees_no_match"):
            return (
                "Step 7/10 — Select employees\n"
                "Some employee names were not found.\n"
                "Please choose from the employees shown in the list, or type names again.\n"
                "You can also reply 'all' to select all employees."
            )

        errs = d.get("employees_overlap_errors") or []
        if errs:
            return (
                "Step 7/10 — Select employees\n"
                "Your selection failed validation:\n\n"
                + "\n".join(f"- {e}" for e in errs)
                + "\n\nChoose different employees, or edit step 3/4."
            )

        return (
            "Step 7/10 — Select employees\n"
            "Type employee names (comma-separated), or reply 'all'.\n"
            "Example: Doha Ahmed, Aisha Omar"
        )

    if step == 8:
        return (
            "Step 8/10 — Break type (optional)\n"
            "Reply 'paid' or 'unpaid', or type 'skip' to continue without a break."
        )

    return (
        "Step 9/10 — Break duration (optional)\n"
        "Provide break duration in minutes (e.g. 30), or type 'skip'."
    )

    